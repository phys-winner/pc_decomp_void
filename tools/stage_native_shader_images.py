"""Stage PE images with embedded SM2/SM3 programs replaced by 16-byte references.

The generated inputs and the original game trees are read only. Output lives
under build/session-20261130/native-image-shaders/. d3dx9_36.dll stays out of
the shipped set, matching tools/build_game_apk.py lifted_images().

    python -B tools/stage_native_shader_images.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_game_apk import lifted_images
from build_shaderlib import SHADER_VERSIONS, bytecode_valid, fnv64, shader_host_size

MAGIC = 0x52534956  # 'VISR'
REF_SIZE = 16
MAX_SHADER = 8192
# D3DSIO_NOP through D3DSIO_BREAKP. Comment tokens are not opcodes.
MAX_OPCODE = 95
CTAB_FOURCC = 0x42415443
DXBC_MAGIC = b"DXBC"
VERSION_NEEDLES = tuple(struct.pack("<I", version) for version in sorted(SHADER_VERSIONS))
CTAB_NEEDLE = struct.pack("<I", CTAB_FOURCC)
# ps_3_0 + END. The 8-byte representative. Not patched here.
STANDIN_8 = bytes((0x00, 0x03, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00))
# vs_3_0 / ps_3_0 cover tokens from android/host/void_cover.h. Not patched here.
COVER_VS = bytes((
    0x00, 0x03, 0xFE, 0xFF, 0xFE, 0xFF, 0x02, 0x00, 0x53, 0x54, 0x4E, 0x44,
    0x01, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00))
COVER_PS = bytes((
    0x00, 0x03, 0xFF, 0xFF, 0xFE, 0xFF, 0x02, 0x00, 0x53, 0x54, 0x4E, 0x44,
    0x02, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00))
# Bytecode FNV and (size, stage) of the nine RendererD3D programs.
PINNED = {
    0xC294F234BCDAFAE7: (20, 1),
    0x804C22DF6CD0A41D: (32, 1),
    0x72FF24EBD721EEA8: (28, 1),
    0x13D621ACDC2F2853: (60, 1),
    0x0F88561757213DC8: (32, 1),
    0x9DCD487E4A256370: (76, 1),
    0x6424DC6C2FAE32C9: (84, 0),
    0xED5D4498EFE63042: (108, 0),
    0x03E0BFA2410BEF9A: (184, 0),
}
DEFAULT_LIBRARY = ROOT / "build/shaderlib/void_shaderlib_native.bin"
DEFAULT_DEST = ROOT / "build/session-20261130/native-image-shaders"


class StageError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def reference_bytes(stage: int, material: int, size: int) -> bytes:
    """16-byte VISR record, then zeros through the original blob length."""
    if size < REF_SIZE or stage not in (0, 1):
        raise StageError(f"reference does not fit a {size}-byte stage {stage} blob")
    out = bytearray(size)
    struct.pack_into("<IIQ", out, 0, MAGIC, stage, material)
    return bytes(out)


def decode_reference(blob: bytes):
    """(stage, material) from the first 16 bytes, or None."""
    if len(blob) < REF_SIZE:
        return None
    magic, stage, material = struct.unpack_from("<IIQ", blob, 0)
    if magic != MAGIC or stage > 1:
        return None
    return stage, material


def stage_of_version(version: int) -> int:
    kind = version >> 16
    if kind == 0xFFFE:
        return 0
    if kind == 0xFFFF:
        return 1
    raise StageError(f"shader version {version:08x} is not a vertex or pixel program")


def opcodes_in_bounds(blob: bytes) -> bool:
    """Host size walk, plus an opcode allow-list. The end token is the last dword."""
    if shader_host_size(blob, 0) != len(blob):
        return False
    if not bytecode_valid(blob):
        return False
    pos = 4
    while pos < len(blob):
        token = u32(blob, pos)
        if token == 0x0000FFFF:
            return pos + 4 == len(blob)
        if (token & 0xFFFF) == 0xFFFE:
            dwords = (token >> 16) & 0x7FFF
            nxt = pos + 4 + 4 * dwords
            if nxt > len(blob):
                return False
            pos = nxt
            continue
        opcode = token & 0xFFFF
        if opcode > MAX_OPCODE:
            return False
        length = (token >> 24) & 0x0F
        if opcode == 0x0051 and not length:
            length = 5
        nxt = pos + 4 + 4 * length
        if nxt > len(blob):
            return False
        pos = nxt
    return False


def _ctab_body(payload: bytes, offset: int) -> dict | None:
    """D3DXSHADER_CONSTANTTABLE at payload[offset:]. Not an instruction program.

    Creator, ConstantInfo and TypeInfo are byte offsets from the start of this
    table. A Version field here is the profile the constants were compiled for.
    """
    if offset < 0 or offset + 28 > len(payload):
        return None
    size, _creator, version, constants, const_info = struct.unpack_from("<IIIII", payload, offset)
    if size < 28 or offset + size > len(payload):
        return None
    if version not in SHADER_VERSIONS:
        return None
    if constants > 4096:
        return None
    if constants and (const_info < 28 or const_info + 20 * constants > size):
        return None
    scalars = 0
    for index in range(constants):
        info = offset + const_info + 20 * index
        if info + 20 > len(payload):
            return None
        type_info = u32(payload, info + 12)
        if type_info < 28 or type_info + 8 > size or offset + type_info + 8 > len(payload):
            return None
        klass, typ = struct.unpack_from("<HH", payload, offset + type_info)
        if klass == 0 and typ <= 2:
            scalars += 1
    return {"version": version, "constants": constants, "scalar_constants": scalars}


def _ctab_version_at(data: bytes, pos: int) -> bool:
    """pos is the Version dword of a constant table, not an instruction program."""
    if pos < 12 or (pos - 12) % 4 or pos + 4 > len(data):
        return False
    if u32(data, pos - 12) != CTAB_FOURCC:
        return False
    body = _ctab_body(data, pos - 8)
    return body is not None and body["version"] == u32(data, pos)


def _aligned_finds(data: bytes, start: int, end: int, needle: bytes):
    pos = start
    while pos < end:
        at = data.find(needle, pos, end)
        if at < 0:
            return
        if at % 4 == 0:
            yield at
        pos = at + 1


def comments_in(blob: bytes, file_off: int) -> list:
    """CTAB comments inside one proven shader. The shader itself stays one program."""
    found = []
    pos = 4
    while pos + 4 <= len(blob):
        token = u32(blob, pos)
        if token == 0x0000FFFF:
            break
        if (token & 0xFFFF) == 0xFFFE:
            dwords = (token >> 16) & 0x7FFF
            if dwords >= 2 and pos + 8 <= len(blob) and u32(blob, pos + 4) == CTAB_FOURCC:
                body = _ctab_body(blob, pos + 8)
                if body:
                    body["offset"] = file_off + pos + 4
                    body["where"] = "shader-comment"
                    found.append(body)
            pos += 4 + 4 * dwords
            continue
        opcode = token & 0xFFFF
        length = (token >> 24) & 0x0F
        if opcode == 0x0051 and not length:
            length = 5
        pos += 4 + 4 * length
    return found


def _structured_dxbc(data: bytes) -> list:
    """Same container check as launcher/tools/shader_apk.py. Not an SM scan."""
    found = []
    start = 0
    while True:
        at = data.find(DXBC_MAGIC, start)
        if at < 0 or at + 32 > len(data):
            break
        version, length, count = struct.unpack_from("<III", data, at + 20)
        if version == 1 and 0 < count <= 256 and 32 + 4 * count <= length <= len(data) - at:
            try:
                offsets = struct.unpack_from(f"<{count}I", data, at + 32)
            except struct.error:
                offsets = ()
            for rel in offsets:
                if 32 + 4 * count <= rel <= length - 8 and at + rel + 8 <= len(data):
                    kind, nbytes = struct.unpack_from("<4sI", data, at + rel)
                    if kind in (b"SHDR", b"SHEX", b"DXIL") and 0 < nbytes <= length - rel - 8:
                        found.append({"offset": at, "length": length})
                        break
        start = at + 4
    return found


def _ranges_for(data: bytes, container: str) -> list:
    if container == "raw":
        return [{"name": "raw", "start": 0, "end": len(data), "va": 0, "image_base": 0}]
    if container == "pe":
        return _pe_ranges(data)
    if container == "elf":
        return _elf_ranges(data)
    raise StageError(f"unknown container {container}")


def detect_container(data: bytes) -> str:
    if len(data) >= 2 and data[:2] == b"MZ":
        return "pe"
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        return "elf"
    return "raw"


def _pe_ranges(data: bytes) -> list:
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise StageError("not a PE image")
    lfanew = u32(data, 0x3C)
    if lfanew + 24 > len(data) or data[lfanew:lfanew + 4] != b"PE\0\0":
        raise StageError("PE signature")
    coff = lfanew + 4
    _machine, nsections, _t, _sym, _ns, opt_size, _chars = struct.unpack_from("<HHIIIHH", data, coff)
    opt = coff + 20
    if opt + opt_size > len(data) or opt_size < 32:
        raise StageError("PE optional header")
    magic = struct.unpack_from("<H", data, opt)[0]
    if magic == 0x10B:
        image_base = u32(data, opt + 28)
    elif magic == 0x20B and opt + 32 <= len(data):
        image_base = struct.unpack_from("<Q", data, opt + 24)[0]
    else:
        raise StageError(f"PE optional magic {magic:04x}")
    sec = opt + opt_size
    if sec + 40 * nsections > len(data):
        raise StageError("PE section table")
    ranges = []
    for index in range(nsections):
        raw = data[sec + index * 40:sec + (index + 1) * 40]
        name = raw[:8].split(b"\0", 1)[0].decode("ascii", "replace")
        _vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", raw, 8)
        if raw_size == 0 or raw_ptr == 0:
            continue
        start, end = raw_ptr, raw_ptr + raw_size
        if end > len(data):
            raise StageError(f"section {name} extends past the file")
        ranges.append({
            "name": name, "start": start, "end": end, "va": va, "image_base": image_base,
        })
    if not ranges:
        raise StageError("PE image has no raw sections")
    return ranges


def _elf_ranges(data: bytes) -> list:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise StageError("not an ELF image")
    elf_class = data[4]
    endian = "<" if data[5] == 1 else ">"
    if elf_class == 1:
        if len(data) < 46:
            raise StageError("ELF header")
        e_phoff = struct.unpack_from(endian + "I", data, 28)[0]
        e_phentsize = struct.unpack_from(endian + "H", data, 42)[0]
        e_phnum = struct.unpack_from(endian + "H", data, 44)[0]
        load_off, load_sz = 4, 16
        min_phentsize = 32
    elif elf_class == 2:
        if len(data) < 64:
            raise StageError("ELF header")
        e_phoff = struct.unpack_from(endian + "Q", data, 32)[0]
        e_phentsize = struct.unpack_from(endian + "H", data, 54)[0]
        e_phnum = struct.unpack_from(endian + "H", data, 56)[0]
        load_off, load_sz = 8, 32
        min_phentsize = 56
    else:
        raise StageError("ELF class")
    if e_phnum == 0 or e_phnum > 512 or e_phentsize < min_phentsize or e_phoff > len(data):
        raise StageError("ELF program header")
    ranges = []
    for index in range(e_phnum):
        at = e_phoff + index * e_phentsize
        if at + e_phentsize > len(data):
            raise StageError("ELF program header")
        p_type = struct.unpack_from(endian + "I", data, at)[0]
        if p_type != 1:
            continue
        p_offset = struct.unpack_from(endian + ("I" if elf_class == 1 else "Q"), data, at + load_off)[0]
        p_filesz = struct.unpack_from(endian + ("I" if elf_class == 1 else "Q"), data, at + load_sz)[0]
        if p_offset + p_filesz > len(data):
            raise StageError("ELF load extends past the file")
        ranges.append({
            "name": f"PT_LOAD{index}", "start": p_offset, "end": p_offset + p_filesz,
            "va": 0, "image_base": 0,
        })
    if not ranges:
        raise StageError("ELF image has no load segments")
    return ranges


def _locate(ranges: list, offset: int, size: int) -> dict:
    for span in ranges:
        if span["start"] <= offset and offset + size <= span["end"]:
            delta = offset - span["start"]
            rva = span["va"] + delta
            return {
                "section": span["name"],
                "rva": rva,
                "va": span["image_base"] + rva,
            }
    raise StageError(f"shader at {offset} is not inside one section")


def _standin_kind(blob: bytes):
    if blob == STANDIN_8:
        return "builtin-8"
    if blob == COVER_VS:
        return "cover-20-vs"
    if blob == COVER_PS:
        return "cover-20-ps"
    return None


def scan_sm_bytecode(data: bytes, container: str | None = None) -> dict:
    """Genuine SM instruction programs in a PE, ELF, or raw buffer.

    CTAB headers and the 8-byte / 20-byte stand-ins are reported apart from
    programs. A DXBC container is reported and is not an SM program. Scanning
    a native shader library for raw SM byte patterns is a separate check.
    """
    if container is None:
        container = detect_container(data)
    ranges = _ranges_for(data, container)
    programs = []
    malformed = []
    standins = []
    ctabs = []
    covered = []
    for span in ranges:
        hits = []
        for needle in VERSION_NEEDLES:
            hits.extend(_aligned_finds(data, span["start"], span["end"], needle))
        for pos in sorted(hits):
            version = u32(data, pos)
            if _ctab_version_at(data, pos):
                continue
            host = shader_host_size(data, pos)
            reason = None
            blob = b""
            if not host or host % 4 or host < 8 or pos + host > span["end"] or host > MAX_SHADER:
                reason = "truncated-or-oversize"
            else:
                blob = data[pos:pos + host]
                if not bytecode_valid(blob) or not opcodes_in_bounds(blob):
                    reason = "opcode-boundary"
            if reason:
                malformed.append({"offset": pos, "reason": reason, "section": span["name"]})
                continue
            where = _locate(ranges, pos, host)
            kind = _standin_kind(blob)
            if kind:
                standins.append({
                    "kind": kind, "offset": pos, "size": host,
                    "stage": stage_of_version(version), **where,
                })
            else:
                key = fnv64(blob)
                programs.append({
                    "offset": pos, "size": host, "material": key,
                    "stage": stage_of_version(version), "version": version, **where,
                })
                ctabs.extend(comments_in(blob, pos))
            covered.append((pos, pos + host))
    for span in ranges:
        for pos in _aligned_finds(data, span["start"], span["end"], CTAB_NEEDLE):
            if any(a <= pos < b for a, b in covered):
                continue
            body = _ctab_body(data, pos + 4)
            if not body:
                continue
            body["offset"] = pos
            body["where"] = "aligned-header"
            ctabs.append(body)
    return {
        "container": container,
        "programs": programs,
        "malformed": malformed,
        "standins": standins,
        "ctabs": ctabs,
        "dxbc": _structured_dxbc(data),
    }


def _outside_identical(original: bytes, staged: bytes, patches: list) -> bool:
    """Every byte that is not inside a patch is unchanged. Patches may abut."""
    if len(original) != len(staged):
        return False
    cursor = 0
    for start, size in sorted((item["file_offset"], item["original_size"]) for item in patches):
        if start < cursor or start + size > len(original):
            return False
        if original[cursor:start] != staged[cursor:start]:
            return False
        cursor = start + size
    return original[cursor:] == staged[cursor:]


def _overlaps(programs: list) -> bool:
    order = sorted(programs, key=lambda item: item["offset"])
    for left, right in zip(order, order[1:]):
        if left["offset"] + left["size"] > right["offset"]:
            return True
    return False


def stage_buffer(data: bytes, materials: dict, *, container: str = "raw",
                 require_keys: set | None = None, name: str = "buffer") -> tuple[bytes, dict]:
    """Replace proven pinned SM programs. Refuse malformed, short, overlap, and surprises."""
    report = scan_sm_bytecode(data, container)
    classified = {item["offset"] for item in report["programs"] + report["standins"] + report["malformed"]}
    for needle in VERSION_NEEDLES:
        for pos in _aligned_finds(data, 0, len(data), needle):
            if pos in classified or _ctab_version_at(data, pos):
                continue
            raise StageError(f"{name}: shader version at {pos} is outside a scanned section")
    if report["dxbc"]:
        raise StageError(f"{name}: structured DXBC container")
    if report["malformed"]:
        sample = report["malformed"][0]
        raise StageError(f"{name}: malformed shader at {sample['offset']} ({sample['reason']})")
    blobs = report["programs"] + report["standins"]
    if _overlaps(blobs):
        raise StageError(f"{name}: overlapping shader candidates")
    out = bytearray(data)
    patches = []
    seen = []
    for program in report["programs"]:
        key = program["material"]
        pinned = PINNED.get(key)
        if program["size"] < REF_SIZE:
            raise StageError(f"{name}: shader {key:016x} is shorter than 16 bytes")
        if pinned is None:
            raise StageError(f"{name}: unexpected shader {key:016x} ({program['size']} bytes)")
        expect_size, expect_stage = pinned
        if program["size"] != expect_size or program["stage"] != expect_stage:
            raise StageError(f"{name}: shader {key:016x} does not match the pinned size or stage")
        row = materials.get(key)
        if row is None or row[1] != expect_stage:
            raise StageError(f"{name}: native library has no material {key:016x} stage {expect_stage}")
        replacement = reference_bytes(expect_stage, key, expect_size)
        start = program["offset"]
        if data[start:start + expect_size] == replacement:
            raise StageError(f"{name}: shader {key:016x} was already a reference")
        out[start:start + expect_size] = replacement
        seen.append(key)
        if seen.count(key) != 1:
            raise StageError(f"{name}: duplicate shader {key:016x}")
        patches.append({
            "file_offset": start,
            "rva": program["rva"],
            "va": program["va"],
            "section": program["section"],
            "stage": expect_stage,
            "material": f"{key:016x}",
            "original_size": expect_size,
            "native_program": row[0],
        })
    if require_keys is not None and set(seen) != set(require_keys):
        missing_keys = set(require_keys) - set(seen)
        for key in sorted(missing_keys):
            size, stage = PINNED[key]
            if reference_bytes(stage, key, size) in data:
                raise StageError(f"{name}: shader {key:016x} was already a reference")
        missing = sorted(f"{key:016x}" for key in missing_keys)
        extra = sorted(f"{key:016x}" for key in set(seen) - set(require_keys))
        raise StageError(f"{name}: pinned inventory missing {missing} extra {extra}")
    if _overlaps(report["standins"] + report["programs"]):
        raise StageError(f"{name}: stand-in overlaps a shader")
    staged = bytes(out)
    after = scan_sm_bytecode(staged, container)
    if after["programs"] or after["malformed"] or after["dxbc"]:
        raise StageError(f"{name}: staged image still has executable shader bytecode")
    return staged, {
        "patches": patches,
        "standins": report["standins"],
        "ctabs": report["ctabs"],
        "programs_before": len(report["programs"]),
    }


def load_vsln_materials(path: Path) -> dict:
    """Material table only. SPIR-V and GLSL payloads are not read.

    Other rows may alias a program whose record stores a different material.
    The nine pinned keys must name a program record with that same material
    and stage. The record is 64 bytes: material at 0, stage at 28.
    """
    with path.open("rb") as handle:
        header = handle.read(64)
        if len(header) < 64 or header[:4] != b"VSLN":
            raise StageError(f"{path} is not a VSLN library")
        version, _nident, nprog, nmat, _nerr, _ident, prog_off, mat_off = struct.unpack_from("<IIIIIIII", header, 4)
        if version != 2 or nmat == 0 or nprog == 0:
            raise StageError(f"{path} is not a VSLN version 2 library")
        handle.seek(mat_off)
        table = handle.read(nmat * 16)
        if len(table) != nmat * 16:
            raise StageError("VSLN material table is truncated")
        rows = [struct.unpack_from("<QII", table, index * 16) for index in range(nmat)]
        keys = [row[0] for row in rows]
        if keys != sorted(keys):
            raise StageError("VSLN material table is not sorted")
        found = {}
        for key, program, stage in rows:
            if stage > 1 or program >= nprog:
                raise StageError(f"material {key:016x} points outside the program table")
            found[key] = (program, stage)
        for key, (_size, stage) in PINNED.items():
            row = found.get(key)
            if row is None or row[1] != stage:
                raise StageError(f"native library is missing pinned material {key:016x} stage {stage}")
            program = row[0]
            handle.seek(prog_off + program * 64)
            record = handle.read(64)
            if len(record) != 64:
                raise StageError("VSLN program record is truncated")
            rec_mat = struct.unpack_from("<Q", record, 0)[0]
            rec_stage = struct.unpack_from("<I", record, 28)[0]
            if rec_mat != key or rec_stage != stage:
                raise StageError(f"material {key:016x} disagrees with program {program}")
    return found


def shipped_images() -> list:
    """Files build_game_apk.lifted_images puts in the APK. d3dx9_36.dll is absent."""
    images = []
    for release in (None, "tension"):
        folder, files = lifted_images(release)
        for path in files:
            if path.name.lower() == "d3dx9_36.dll":
                raise StageError("lifted_images returned d3dx9_36.dll")
            images.append((folder, path))
    if not any(path.name == "RendererD3D.dll" for _folder, path in images):
        raise StageError("shipped images do not include RendererD3D.dll")
    return images


def stage_shipped(dest: Path, library: Path) -> dict:
    """Copy every shipped image and patch proven SM programs. Sources stay put."""
    materials = load_vsln_materials(library)
    images = shipped_images()
    before = {path: sha256_file(path) for _folder, path in images}
    dest.mkdir(parents=True, exist_ok=True)
    files = []
    patch_count = 0
    for folder, path in images:
        data = path.read_bytes()
        if sha256_bytes(data) != before[path]:
            raise StageError(f"{path} changed while it was being read")
        require = set(PINNED) if path.name == "RendererD3D.dll" else set()
        staged, detail = stage_buffer(
            data, materials, container="pe", require_keys=require, name=f"{folder}/{path.name}")
        if len(staged) != len(data):
            raise StageError(f"{path.name} length changed")
        if not _outside_identical(data, staged, detail["patches"]):
            raise StageError(f"{path.name} changed a byte outside a shader")
        out_dir = dest / "staged" / folder
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / path.name
        out_path.write_bytes(staged)
        patch_count += len(detail["patches"])
        files.append({
            "edition": folder,
            "name": path.name,
            "source": path.relative_to(ROOT).as_posix(),
            "source_sha256": before[path],
            "staged": out_path.relative_to(ROOT).as_posix(),
            "staged_sha256": sha256_bytes(staged),
            "size": len(data),
            "programs_before": detail["programs_before"],
            "standins": detail["standins"],
            "patches": detail["patches"],
        })
    after = {path: sha256_file(path) for _folder, path in images}
    if after != before:
        raise StageError("a source image hash changed")
    receipt = {
        "library": library.relative_to(ROOT).as_posix() if library.is_relative_to(ROOT) else str(library),
        "library_sha256": sha256_file(library),
        "reference_magic": "VISR",
        "reference_size": REF_SIZE,
        "patch_count": patch_count,
        "excluded": ["d3dx9_36.dll"],
        "files": files,
    }
    text = json.dumps(receipt, indent=2, sort_keys=True) + "\n"
    (dest / "receipt.json").write_text(text, encoding="utf-8", newline="\n")
    return receipt


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--library", type=Path, default=DEFAULT_LIBRARY)
    args = parser.parse_args(argv)
    receipt = stage_shipped(args.dest, args.library)
    print(f"staged {len(receipt['files'])} images, {receipt['patch_count']} shader references")
    print(args.dest / "receipt.json")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StageError as exc:
        raise SystemExit(str(exc))
