"""Staged PE images replace proven SM programs with 16-byte VISR references.

Runs tools/stage_native_shader_images.py on the images build_game_apk packs,
and checks the C header against that writer's bytes. No APK and no engine build.
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment
from stage_native_shader_images import (
    COVER_PS,
    COVER_VS,
    DEFAULT_DEST,
    DEFAULT_LIBRARY,
    PINNED,
    REF_SIZE,
    STANDIN_8,
    StageError,
    _pe_ranges,
    decode_reference,
    load_vsln_materials,
    reference_bytes,
    scan_sm_bytecode,
    sha256_file,
    stage_buffer,
    stage_shipped,
)

CTAB = 0x42415443
END = 0x0000FFFF
DEST = DEFAULT_DEST
LIBRARY = DEFAULT_LIBRARY
PROBE_C = ROOT / "tests/shader_image_ref_probe.c"


def expect_error(data, text, **kwargs):
    try:
        stage_buffer(data, kwargs.pop("materials", {}), **kwargs)
    except StageError as exc:
        message = str(exc)
        if text not in message:
            raise SystemExit(f"expected {text!r} in {message!r}")
        return message
    raise SystemExit(f"stage_buffer accepted a buffer that must fail ({text})")


def nop_shader(version, nops):
    return struct.pack("<I", version) + (b"\x00\x00\x00\x00" * nops) + struct.pack("<I", END)


def pe_wrap(blob):
    dos = bytearray(64)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 64)
    coff = struct.pack("<HHIIIHH", 0x14C, 1, 0, 0, 0, 96, 0x2102)
    opt = bytearray(96)
    struct.pack_into("<H", opt, 0, 0x10B)
    struct.pack_into("<I", opt, 28, 0x10000000)
    raw_ptr = 224
    section = b".text\0\0\0" + struct.pack("<IIIIIIHHI", len(blob), 0x1000, len(blob), raw_ptr, 0, 0, 0, 0, 0x60000020)
    image = bytes(dos) + b"PE\0\0" + coff + bytes(opt) + section + blob
    if len(image) != raw_ptr + len(blob):
        raise SystemExit("PE fixture size")
    return image


def elf_wrap(blob, elf64):
    if not elf64:
        payload = 84
        header = bytearray(52)
        header[0:4] = b"\x7fELF"
        header[4] = 1
        header[5] = 1
        header[6] = 1
        struct.pack_into("<HHI", header, 16, 2, 3, 1)
        struct.pack_into("<III", header, 24, 0, 52, 0)
        struct.pack_into("<IHHHHHH", header, 36, 0, 52, 32, 1, 0, 0, 0)
        phdr = struct.pack("<IIIIIIII", 1, payload, 0x1000, 0x1000, len(blob), len(blob), 5, 4)
        image = bytes(header) + phdr + blob
    else:
        payload = 120
        header = bytearray(64)
        header[0:4] = b"\x7fELF"
        header[4] = 2
        header[5] = 1
        header[6] = 1
        struct.pack_into("<HHI", header, 16, 2, 0x3E, 1)
        struct.pack_into("<QQQ", header, 24, 0, 64, 0)
        struct.pack_into("<IHHHHHH", header, 48, 0, 64, 56, 1, 0, 0, 0)
        phdr = struct.pack("<IIQQQQQQ", 1, 5, payload, 0x1000, 0x1000, len(blob), len(blob), 8)
        image = bytes(header) + phdr + blob
    if image[payload:payload + len(blob)] != blob:
        raise SystemExit("ELF fixture size")
    return image


def ctab_table():
    """Fourcc plus one scalar int constant. Version is a header field, not code."""
    const = struct.pack("<IHHHHII", 0, 0, 0, 1, 0, 48, 0)
    header = struct.pack("<IIIIIII", 56, 0, 0xFFFF0200, 1, 28, 0, 0)
    table = header + const + struct.pack("<HHHH", 0, 2, 1, 1)
    if len(table) != 56 or len(const) != 20:
        raise SystemExit("CTAB fixture size")
    return struct.pack("<I", CTAB) + table


def shader_with_ctab():
    payload = ctab_table()
    token = 0xFFFE | ((len(payload) // 4) << 16)
    return struct.pack("<II", 0xFFFF0200, token) + payload + struct.pack("<I", END)


def dxbc_container():
    chunk = b"SHDR" + struct.pack("<I", 4) + b"\x00\x00\x00\x00"
    offset = 36
    length = offset + len(chunk)
    return b"DXBC" + (b"\x00" * 16) + struct.pack("<III", 1, length, 1) + struct.pack("<I", offset) + chunk


def overlap_pair():
    inner = nop_shader(0xFFFE0200, 2)
    if len(inner) != 16:
        raise SystemExit("inner shader")
    outer = struct.pack("<II", 0xFFFE0101, 0x04000001) + inner + struct.pack("<I", END)
    if len(outer) < 16:
        raise SystemExit("outer shader")
    return outer


def write_vsln(path, rows, records, version=2):
    nprog = (max(records) + 1) if records else 1
    prog_off = 64
    mat_off = prog_off + nprog * 64
    blob = bytearray(mat_off + len(rows) * 16)
    blob[0:4] = b"VSLN"
    struct.pack_into("<IIIIIIII", blob, 4, version, 0, nprog, len(rows), 0, 64, prog_off, mat_off)
    for program, (material, stage) in records.items():
        base = prog_off + program * 64
        struct.pack_into("<Q", blob, base, material)
        struct.pack_into("<I", blob, base + 28, stage)
    for index, (key, program, stage) in enumerate(rows):
        struct.pack_into("<QII", blob, mat_off + index * 16, key, program, stage)
    path.write_bytes(blob)


def check_reference_format():
    if struct.pack("<I", 0x52534956) != b"VISR":
        raise SystemExit("VISR is not little-endian")
    for magic in (0xFFFF0200, 0xFFFE0101, 0x54580100, 0x43425844, CTAB, 0x4B545356):
        if magic == 0x52534956:
            raise SystemExit("reference magic collides")
    sample = reference_bytes(1, 0xC294F234BCDAFAE7, 20)
    if len(sample) != 20 or sample[16:] != b"\x00" * 4:
        raise SystemExit("reference padding")
    if decode_reference(sample) != (1, 0xC294F234BCDAFAE7):
        raise SystemExit("decode_reference")
    if decode_reference(sample[:15]) is not None:
        raise SystemExit("short decode")
    try:
        reference_bytes(1, 1, 12)
    except StageError:
        pass
    else:
        raise SystemExit("12-byte reference was accepted")


def check_scanner_and_refusals(real_blob, real_key, real_stage, materials):
    unexpected = nop_shader(0xFFFE0200, 2)
    report = scan_sm_bytecode(unexpected)
    if len(report["programs"]) != 1 or report["standins"] or report["malformed"]:
        raise SystemExit(f"16-byte shader scan {report}")
    expect_error(unexpected, "unexpected shader")
    expect_error(nop_shader(0xFFFE0200, 0), "shorter than 16")
    expect_error(struct.pack("<II", 0xFFFE0200, 0x05000001), "truncated-or-oversize")
    expect_error(struct.pack("<III", 0xFFFE0200, 0x000000C8, END), "opcode-boundary")
    expect_error(overlap_pair(), "overlapping shader candidates")
    expect_error(dxbc_container(), "structured DXBC")
    dxbc_report = scan_sm_bytecode(dxbc_container())
    if dxbc_report["programs"] or not dxbc_report["dxbc"]:
        raise SystemExit(f"DXBC classified as SM {dxbc_report}")

    poked = bytearray(pe_wrap(b"\x00" * 32))
    struct.pack_into("<I", poked, 8, 0xFFFE0200)
    expect_error(bytes(poked), "outside a scanned section", container="pe")
    try:
        stage_buffer(b"MZ" + b"\x00" * 80, {}, container="pe")
    except StageError:
        pass
    else:
        raise SystemExit("truncated PE was accepted")

    stand = b"\x11\x22\x33\x44" + STANDIN_8 + COVER_VS + COVER_PS + b"\x55"
    staged, detail = stage_buffer(stand, {}, require_keys=set())
    if staged != stand or detail["programs_before"] or len(detail["standins"]) != 3:
        raise SystemExit(f"stand-ins were patched {detail}")
    kinds = sorted(item["kind"] for item in detail["standins"])
    if kinds != ["builtin-8", "cover-20-ps", "cover-20-vs"]:
        raise SystemExit(kinds)

    commented = shader_with_ctab()
    commented_report = scan_sm_bytecode(commented)
    if len(commented_report["programs"]) != 1 or len(commented_report["ctabs"]) != 1:
        raise SystemExit(f"comment CTAB scan {commented_report}")
    if commented_report["ctabs"][0]["scalar_constants"] != 1:
        raise SystemExit(commented_report["ctabs"])
    if commented_report["ctabs"][0]["where"] != "shader-comment":
        raise SystemExit(commented_report["ctabs"])
    expect_error(commented, "unexpected shader")
    lone = b"\x00" * 8 + ctab_table()
    lone_report = scan_sm_bytecode(lone)
    if lone_report["programs"] or lone_report["malformed"] or len(lone_report["ctabs"]) != 1:
        raise SystemExit(f"lone CTAB scan {lone_report}")
    if lone_report["ctabs"][0]["where"] != "aligned-header":
        raise SystemExit(lone_report["ctabs"])
    staged, detail = stage_buffer(lone, {}, require_keys=set())
    if staged != lone or detail["programs_before"]:
        raise SystemExit("lone CTAB was treated as a program")

    wrapped = pe_wrap(real_blob)
    staged, detail = stage_buffer(wrapped, materials, container="pe", require_keys={real_key})
    if detail["programs_before"] != 1 or len(detail["patches"]) != 1:
        raise SystemExit(detail)
    patch = detail["patches"][0]
    if patch["file_offset"] != 224 or patch["section"] != ".text":
        raise SystemExit(patch)
    if patch["rva"] != 0x1000 or patch["va"] != 0x10001000:
        raise SystemExit(patch)
    body = staged[224:224 + len(real_blob)]
    if body != reference_bytes(real_stage, real_key, len(real_blob)):
        raise SystemExit("PE reference bytes")
    if scan_sm_bytecode(staged, "pe")["programs"]:
        raise SystemExit("staged PE still has a program")
    ranges = _pe_ranges(wrapped)
    span = ranges[0]
    if patch["rva"] != span["va"] + (patch["file_offset"] - span["start"]):
        raise SystemExit("RVA")

    for elf64 in (False, True):
        image = elf_wrap(real_blob, elf64)
        found = scan_sm_bytecode(image, "elf")
        if len(found["programs"]) != 1 or found["programs"][0]["material"] != real_key:
            raise SystemExit(f"ELF64={elf64} scan {found}")
        staged, detail = stage_buffer(image, materials, container="elf", require_keys={real_key})
        if scan_sm_bytecode(staged, "elf")["programs"]:
            raise SystemExit(f"ELF64={elf64} still has a program")

    expect_error(real_blob, "no material", materials={})
    expect_error(real_blob, "extra", materials=materials, require_keys=set())
    gap = real_blob + b"\x00" * 8 + real_blob
    expect_error(gap, "duplicate shader", materials=materials)
    expect_error(b"\x00" * 64, "pinned inventory", materials=materials, require_keys=set(PINNED))
    replaced = reference_bytes(real_stage, real_key, len(real_blob))
    expect_error(replaced, "already a reference", materials=materials, require_keys={real_key})


def check_c_roundtrip():
    scratch = DEST / "probe"
    scratch.mkdir(parents=True, exist_ok=True)
    rows = []
    for key, (size, stage) in PINNED.items():
        blob = reference_bytes(stage, key, REF_SIZE) + struct.pack("<IQ", stage, key)
        if len(blob) != 28:
            raise SystemExit("probe record")
        rows.append(blob)
    rows.sort(key=lambda item: struct.unpack_from("<Q", item, 8)[0])
    source = scratch / "refs.bin"
    written = scratch / "roundtrip.bin"
    source.write_bytes(b"".join(rows))
    compiler, env, _identity = compiler_environment()
    exe = scratch / "shader_image_ref_probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/wd4996",
         "/I" + str(ROOT / "android/host"), str(PROBE_C),
         "/Fo" + str(scratch) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (scratch / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    ran = subprocess.run([str(exe), str(source), str(written)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    if ran.returncode or "PASS" not in text:
        raise SystemExit(text or f"probe exit {ran.returncode}")
    expected = reference_bytes(1, 0xC294F234BCDAFAE7, REF_SIZE)
    if written.read_bytes() != expected:
        raise SystemExit("C write does not match reference_bytes")


def check_library_rejects():
    scratch = DEST / "fixtures"
    scratch.mkdir(parents=True, exist_ok=True)
    missing = scratch / "missing.vsln"
    write_vsln(missing, [(1, 0, 0)], {0: (1, 0)})
    try:
        load_vsln_materials(missing)
    except StageError as exc:
        if "missing pinned material" not in str(exc):
            raise SystemExit(exc)
    else:
        raise SystemExit("library without the pinned keys was accepted")
    rows = []
    records = {}
    for index, (key, (_size, stage)) in enumerate(sorted(PINNED.items())):
        flipped = stage ^ 1 if index == 0 else stage
        rows.append((key, index, stage))
        records[index] = (key, flipped)
    disagree = scratch / "disagree.vsln"
    write_vsln(disagree, rows, records)
    try:
        load_vsln_materials(disagree)
    except StageError as exc:
        if "disagrees with program" not in str(exc):
            raise SystemExit(exc)
    else:
        raise SystemExit("program stage mismatch was accepted")
    unsorted = scratch / "unsorted.vsln"
    write_vsln(unsorted, [(2, 0, 0), (1, 0, 0)], {0: (2, 0)})
    try:
        load_vsln_materials(unsorted)
    except StageError as exc:
        if "not sorted" not in str(exc):
            raise SystemExit(exc)
    else:
        raise SystemExit("unsorted material table was accepted")


def source_stamp(path):
    info = path.stat()
    return sha256_file(path), info.st_size, info.st_mtime_ns


def check_shipped():
    if not LIBRARY.is_file():
        raise SystemExit(f"missing {LIBRARY}")
    from build_game_apk import lifted_images
    watched = []
    for release in (None, "tension"):
        _folder, files = lifted_images(release)
        for path in files:
            if path.name.lower() == "d3dx9_36.dll":
                raise SystemExit("d3dx9_36.dll is in the shipped set")
            watched.append(path)
    for edition in ("input", "tension/input"):
        compiler = ROOT / "generated" / edition / "d3dx9_36.dll"
        if compiler.is_file():
            watched.append(compiler)
    before = {path: source_stamp(path) for path in watched}
    command = [sys.executable, "-B", str(ROOT / "tools/stage_native_shader_images.py"),
               "--dest", str(DEST), "--library", str(LIBRARY)]
    first = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if first.returncode:
        raise SystemExit(first.stdout + first.stderr)
    receipt_path = DEST / "receipt.json"
    first_text = receipt_path.read_bytes()
    first_files = {path: path.read_bytes() for path in (DEST / "staged").rglob("*") if path.is_file()}
    second = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if second.returncode:
        raise SystemExit(second.stdout + second.stderr)
    if receipt_path.read_bytes() != first_text:
        raise SystemExit("second receipt differs")
    second_files = {path: path.read_bytes() for path in (DEST / "staged").rglob("*") if path.is_file()}
    if second_files != first_files:
        raise SystemExit("second staged tree differs")
    after = {path: source_stamp(path) for path in watched}
    if after != before:
        raise SystemExit("a source image changed")
    receipt = json.loads(first_text)
    if receipt["reference_magic"] != "VISR" or receipt["reference_size"] != 16:
        raise SystemExit(receipt)
    if receipt["excluded"] != ["d3dx9_36.dll"] or receipt["patch_count"] != 18:
        raise SystemExit(receipt)
    if any(item["name"].lower() == "d3dx9_36.dll" for item in receipt["files"]):
        raise SystemExit("d3dx9_36.dll leaked into the receipt")
    text = first_text.decode("utf-8")
    if "Users" in text or "C:" in text or "\\" in text:
        raise SystemExit("receipt has a local path")
    rendered = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if rendered != first_text:
        raise SystemExit("receipt is not canonical")
    by_name = {}
    for item in receipt["files"]:
        by_name.setdefault(item["name"], []).append(item)
        if item["name"] == "d3dx9_36.dll":
            raise SystemExit("staged the HLSL compiler")
        staged = ROOT / item["staged"]
        original = ROOT / item["source"]
        if staged.read_bytes() != first_files[staged]:
            raise SystemExit("staged bytes drifted")
        if len(staged.read_bytes()) != item["size"] or len(staged.read_bytes()) != original.stat().st_size:
            raise SystemExit("length changed")
        report = scan_sm_bytecode(staged.read_bytes(), "pe")
        if report["programs"] or report["malformed"] or report["dxbc"]:
            raise SystemExit(f"{item['staged']} still has shader bytecode")
        if item["name"] == "RendererD3D.dll":
            if item["programs_before"] != 9 or len(item["patches"]) != 9 or item["standins"]:
                raise SystemExit(item["name"])
        else:
            if item["programs_before"] or item["patches"] or item["staged_sha256"] != item["source_sha256"]:
                raise SystemExit(item["name"])
        data = original.read_bytes()
        staged_bytes = staged.read_bytes()
        cursor = 0
        for patch in item["patches"]:
            start = patch["file_offset"]
            size = patch["original_size"]
            if data[cursor:start] != staged_bytes[cursor:start]:
                raise SystemExit("byte outside a patch")
            key = int(patch["material"], 16)
            if PINNED[key] != (size, patch["stage"]):
                raise SystemExit("patch is not a pinned shader")
            if staged_bytes[start:start + size] != reference_bytes(patch["stage"], key, size):
                raise SystemExit("patch bytes")
            if decode_reference(staged_bytes[start:start + 16]) != (patch["stage"], key):
                raise SystemExit("patch header")
            cursor = start + size
        if data[cursor:] != staged_bytes[cursor:]:
            raise SystemExit("tail changed")
    renderers = by_name["RendererD3D.dll"]
    if len(renderers) != 2:
        raise SystemExit("both editions need RendererD3D.dll")
    offsets = [[patch["file_offset"] for patch in item["patches"]] for item in renderers]
    if offsets[0] == offsets[1]:
        raise SystemExit("editions were staged at the same offsets")
    paired = sorted(zip(renderers, offsets), key=lambda item: item[0]["edition"])
    lifted, tension = paired
    for left, right in zip(lifted[1], tension[1]):
        if left != right + 8:
            raise SystemExit(f"edition offsets {left} and {right}")
    materials = [(patch["material"], patch["stage"], patch["original_size"]) for patch in lifted[0]["patches"]]
    if materials != [(patch["material"], patch["stage"], patch["original_size"]) for patch in tension[0]["patches"]]:
        raise SystemExit("editions patched different shaders")
    try:
        stage_buffer((ROOT / renderers[0]["staged"]).read_bytes(), load_vsln_materials(LIBRARY),
                     container="pe", require_keys=set(PINNED), name="again")
    except StageError as exc:
        if "already a reference" not in str(exc):
            raise SystemExit(exc)
    else:
        raise SystemExit("staging a reference a second time was accepted")
    again = stage_shipped(DEST, LIBRARY)
    if json.dumps(again, indent=2, sort_keys=True) + "\n" != first_text.decode("utf-8"):
        raise SystemExit("stage_shipped diverged from the CLI")


def main():
    check_reference_format()
    renderer = (ROOT / "generated/input/RendererD3D.dll").read_bytes()
    report = scan_sm_bytecode(renderer, "pe")
    if len(report["programs"]) != 9:
        raise SystemExit("2009 inventory")
    program = report["programs"][0]
    blob = renderer[program["offset"]:program["offset"] + program["size"]]
    materials = load_vsln_materials(LIBRARY)
    if materials[program["material"]][1] != program["stage"]:
        raise SystemExit("native stage")
    check_scanner_and_refusals(blob, program["material"], program["stage"], {program["material"]: materials[program["material"]]})
    check_c_roundtrip()
    check_library_rejects()
    check_shipped()
    print("PASS")


if __name__ == "__main__":
    main()
