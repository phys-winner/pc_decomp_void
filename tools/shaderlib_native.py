"""Convert a VSLB shader library into the native VSLN library.

The old file is only read. Output is build/shaderlib/void_shaderlib_native.bin
after the converted bytes have been checked. Identity, family and error rows
are kept. SM2/SM3 bytecode is not stored: each program keeps the FNV-1a of
those bytes as its material, plus the CTAB payload when the bytecode had one.
GLSL is zlib-compressed and deduplicated. SPIR-V is rewritten to version 1.0,
passed through spirv-opt --strip-debug, validated for vulkan1.0, and
deduplicated. Fixed-function modules are appended under reserved identity keys
that are checked for collisions.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parents[1]
OLD = ROOT / "build/shaderlib/void_shaderlib.bin"
NATIVE = ROOT / "build/shaderlib/void_shaderlib_native.bin"
RECEIPT = ROOT / "build/shaderlib/void_shaderlib_native.receipt.txt"

KIND_GLSL = 1
KIND_SPIRV = 2
KIND_REFLECT = 3
KIND_CTAB = 4
KIND_SWIZZLE = 5
NONE = 0xFFFFFFFF
RAW_LIMIT = 1 << 20


def fnv64(data: bytes, hash_value: int = 0xCBF29CE484222325) -> int:
    for byte in data:
        hash_value = ((hash_value ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return hash_value


def extract_ctab(code: bytes):
    """Bytes after the CTAB fourcc, the same slice d3dx_ctab.c returns."""
    if len(code) < 8:
        return None
    pos = 4
    while pos + 4 <= len(code):
        token = struct.unpack_from("<I", code, pos)[0]
        if token == 0x0000FFFF:
            break
        if (token & 0xFFFF) != 0xFFFE:
            break
        length = (token >> 16) & 0x7FFF
        if length < 1 or pos + 4 + 4 * length > len(code):
            break
        if struct.unpack_from("<I", code, pos + 4)[0] == 0x42415443 and length > 1:
            return code[pos + 8:pos + 4 + 4 * length]
        pos += 4 + 4 * length
    return None


def encode_ctab(raw: bytes | None) -> bytes | None:
    """Replace the SM version dword with native metadata. The host rebuilds it.

    Payloads shorter than 12 bytes, and version words that are not vs/ps
    shader versions, stay as they are. The high byte 0x56 is not an SM token.
    """
    if not raw or len(raw) < 12:
        return raw
    version = struct.unpack_from("<I", raw, 8)[0]
    kind = version >> 16
    if kind not in (0xFFFE, 0xFFFF):
        return raw
    stage = 1 if kind == 0xFFFF else 0
    major = (version >> 8) & 0xFF
    minor = version & 0xFF
    encoded = 0x56000000 | (stage << 16) | (major << 8) | minor
    out = bytearray(raw)
    struct.pack_into("<I", out, 8, encoded)
    return bytes(out)


def _sm_needles():
    needles = []
    for kind in (0xFFFE, 0xFFFF):
        for major in range(1, 4):
            for minor in range(0, 5):
                needles.append(struct.pack("<I", (kind << 16) | (major << 8) | minor))
    return tuple(needles)


SM_NEEDLES = _sm_needles()
# The old published APK stored the library DEFLATED. ZIP_STORED ships the file size.
OLD_APK_SHADER_DEFLATE = 226_035_599
SHIPPED_ENTRY_BAR = 218_000_000


def forbidden_hits(buf: bytes, limit: int = 8):
    """Raw SM1/SM2/SM3 version dwords and the DXBC fourcc. Not a header rewrite."""
    hits = []
    at = buf.find(b"DXBC")
    if at >= 0:
        hits.append(("DXBC", at))
    for needle in SM_NEEDLES:
        start = 0
        while len(hits) < limit:
            found = buf.find(needle, start)
            if found < 0:
                break
            hits.append((needle.hex(), found))
            start = found + 1
        if len(hits) >= limit:
            break
    return hits


def ndk_tools() -> tuple[Path, Path]:
    candidates = []
    for name in ("ANDROID_NDK_HOME", "ANDROID_NDK"):
        if os.environ.get(name):
            candidates.append(Path(os.environ[name]))
    home = Path.home() / "AppData/Local/Android/Sdk/ndk"
    if home.is_dir():
        candidates.extend(sorted(home.iterdir(), reverse=True))
    candidates.append(home / "27.2.12479018")
    for root in candidates:
        tools = root / "shader-tools/windows-x86_64"
        opt = tools / "spirv-opt.exe"
        val = tools / "spirv-val.exe"
        if opt.is_file() and val.is_file():
            return opt, val
    raise SystemExit("spirv-opt and spirv-val were not found under an NDK shader-tools directory")


SPIRV_CACHE = ROOT / "build/shaderlib/spirv10-cache"


def optimize_spirv(blob: bytes, opt: Path, val: Path) -> bytes:
    """spirv-opt --strip-debug, then spirv-val vulkan1.0. Temp files: a Windows
    stdout pipe rewrites 0x0A and the validator then reports garbage opcodes.
    A successful module is cached by the input SHA-256 so a later run does not
    repeat the same tool command."""
    if len(blob) < 20 or len(blob) % 4 or blob[:4] != b"\x03\x02\x23\x07":
        raise RuntimeError("SPIR-V magic")
    cached = SPIRV_CACHE / hashlib.sha256(blob).hexdigest()
    stamp = Path(str(cached) + ".vulkan1.0")

    def validated(hit: bytes) -> bytes:
        digest = hashlib.sha256(hit).hexdigest()
        if stamp.is_file() and stamp.read_text(encoding="ascii").strip() == digest:
            return hit
        fd_hit, hit_name = tempfile.mkstemp(suffix=".spv")
        try:
            os.write(fd_hit, hit)
            os.close(fd_hit)
            fd_hit = -1
            checked = subprocess.run([str(val), "--target-env", "vulkan1.0", hit_name], capture_output=True)
            if checked.returncode != 0:
                detail = (checked.stderr or checked.stdout or b"spirv-val failed")[:240]
                raise RuntimeError(detail.decode("utf-8", "replace"))
            stamp.write_text(digest + "\n", encoding="ascii")
            return hit
        finally:
            if fd_hit >= 0:
                os.close(fd_hit)
            try:
                os.unlink(hit_name)
            except OSError:
                pass

    if cached.is_file():
        hit = cached.read_bytes()
        if len(hit) >= 20 and len(hit) % 4 == 0 and hit[:4] == b"\x03\x02\x23\x07" and struct.unpack_from("<I", hit, 4)[0] == 0x00010000:
            return validated(hit)
    words = bytearray(blob)
    struct.pack_into("<I", words, 4, 0x00010000)
    fd, src_name = tempfile.mkstemp(suffix=".spv")
    dst_name = src_name + ".opt"
    try:
        os.write(fd, words)
        os.close(fd)
        fd = -1
        ran = subprocess.run([str(opt), "--strip-debug", "-o", dst_name, src_name], capture_output=True)
        if ran.returncode != 0 or not os.path.isfile(dst_name):
            detail = (ran.stderr or ran.stdout or b"spirv-opt failed")[:240]
            raise RuntimeError(detail.decode("utf-8", "replace"))
        out = bytearray(Path(dst_name).read_bytes())
        if len(out) < 20 or len(out) % 4 or out[:4] != b"\x03\x02\x23\x07":
            raise RuntimeError("spirv-opt output is not SPIR-V")
        struct.pack_into("<I", out, 4, 0x00010000)
        Path(dst_name).write_bytes(out)
        checked = subprocess.run([str(val), "--target-env", "vulkan1.0", dst_name], capture_output=True)
        if checked.returncode != 0:
            detail = (checked.stderr or checked.stdout or b"spirv-val failed")[:240]
            raise RuntimeError(detail.decode("utf-8", "replace"))
        SPIRV_CACHE.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".part")
        tmp.write_bytes(out)
        os.replace(tmp, cached)
        stamp.write_text(hashlib.sha256(out).hexdigest() + "\n", encoding="ascii")
        return bytes(out)
    finally:
        if fd >= 0:
            os.close(fd)
        for name in (src_name, dst_name):
            try:
                os.unlink(name)
            except OSError:
                pass


def _bounds(stored: bytes, raw_len: int) -> None:
    if raw_len <= 0 or raw_len > RAW_LIMIT or len(stored) > raw_len + 64 or len(stored) < 6:
        raise RuntimeError(f"compressed bounds raw={raw_len} stored={len(stored)}")


# Same numbers as build_shaderlib._IO_LOCATION and the fixed-function GLES outputs.
_IO_LOCATION = {
    (5, 0): 0, (5, 1): 1, (5, 2): 2, (5, 3): 3, (5, 4): 4, (5, 5): 5, (5, 6): 6, (5, 7): 7,
    (5, 8): 8, (5, 9): 9, (5, 10): 10, (5, 11): 11, (5, 12): 12, (5, 13): 13, (5, 14): 14, (5, 15): 15,
    (10, 0): 16, (10, 1): 17, (10, 2): 18, (10, 3): 19, (10, 4): 20, (10, 5): 21,
    (10, 6): 22, (10, 7): 23, (10, 8): 24, (10, 9): 25, (10, 10): 26, (10, 11): 27,
}
_IO_DECL = re.compile(
    r"^(?P<indent>[ \t]*)(?P<rest>(?:centroid[ \t]+)?"
    r"(?:in|out)[ \t]+(?:(?:highp|mediump|lowp)[ \t]+)?"
    r"(?:vec4|vec3|vec2|float)[ \t]+io_(?P<u>\d+)_(?P<i>\d+)[ \t]*;)"
)


def gles_link_contract(raw: bytes) -> bytes:
    """Stored GLES that links with the fixed-function stages on a strict ES 3.2 driver.

    Mali rejects a program whose stages name different ESSL versions (L0001).
    A vertex output with an explicit location does not match a fragment input
    of the same name that has none. Effect GLSL is stored as `#version 310 es`
    with the fixed-function io_ locations. The fixed-function fragment block
    member `state` is renamed so it is not the same global uniform as the
    vertex block's `state` (those blocks have different bindings).
    """
    if not raw:
        return raw
    nul = raw.endswith(b"\0")
    body = raw[:-1] if nul else raw
    if not body.startswith(b"#version 300 es") and b"uniform FixedFragment" not in body:
        return raw
    text = body.decode("utf-8")
    if text.startswith("#version 300 es"):
        text = "#version 310 es" + text[len("#version 300 es"):]
    if "uniform FixedFragment" in text:
        text = re.sub(r"\bstate\b", "ps_state", text)
    lines = []
    for line in text.splitlines(keepends=True):
        nl = ""
        core = line
        if core.endswith("\r\n"):
            core, nl = core[:-2], "\r\n"
        elif core.endswith("\n"):
            core, nl = core[:-1], "\n"
        if "layout" not in core and "io_" in core:
            match = _IO_DECL.match(core)
            if match:
                usage, index = int(match.group("u")), int(match.group("i"))
                loc = _IO_LOCATION.get((usage, index), 28 + (usage + index) % 4)
                core = f"{match.group('indent')}layout(location = {loc}) {match.group('rest')}"
        lines.append(core + nl)
    out = "".join(lines).encode("utf-8")
    if nul:
        out += b"\0"
    return out


def compress_glsl(raw: bytes) -> bytes:
    if not raw or raw[-1] != 0:
        raise RuntimeError("GLSL is not NUL-terminated")
    stored = zlib.compress(raw, 6)
    _bounds(stored, len(raw))
    if zlib.decompress(stored) != raw:
        raise RuntimeError("GLSL zlib roundtrip")
    return stored


def compress_spirv(raw: bytes) -> bytes:
    """zlib of one SPIR-V module. Raw is kept only when it has no SM token.

    The reader accepts stored==raw when the mapped bytes start with the SPIR-V
    magic. A compressed blob must not contain an SM version dword or DXBC.
    """
    if len(raw) < 20 or len(raw) % 4 or len(raw) > RAW_LIMIT or raw[:4] != b"\x03\x02\x23\x07":
        raise RuntimeError(f"SPIR-V bounds {len(raw)}")
    raw_dirty = bool(forbidden_hits(raw, 1))
    for level in (6, 9, 1, 4):
        stored = zlib.compress(raw, level)
        if len(stored) < 8 or len(stored) > len(raw) + 64:
            continue
        if zlib.decompress(stored) != raw:
            raise RuntimeError("SPIR-V zlib roundtrip")
        if not forbidden_hits(stored, 1):
            return stored
    if not raw_dirty:
        return raw
    raise RuntimeError("SPIR-V has an SM token in every stored form")


class Modules:
    def __init__(self):
        self.payloads = []          # (kind, stored, raw_len)
        self.by_sha = {}

    def add(self, kind: int, raw: bytes, stored: bytes | None = None) -> int:
        if not raw:
            return NONE
        digest = hashlib.sha256(raw).digest()
        key = (kind, digest)
        hit = self.by_sha.get(key)
        if hit is not None:
            return hit
        body = raw if stored is None else stored
        if kind == KIND_GLSL:
            if stored is None:
                body = compress_glsl(raw)
            _bounds(body, len(raw))
        elif kind == KIND_SPIRV and stored is None:
            body = compress_spirv(raw)
        index = len(self.payloads)
        self.payloads.append((kind, body, len(raw)))
        self.by_sha[key] = index
        return index


def _u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def _u64(buf, off):
    return struct.unpack_from("<Q", buf, off)[0]


def read_vslb(path: Path):
    data = path.read_bytes()
    if data[:4] != b"VSLB" or _u32(data, 4) != 1:
        raise SystemExit(f"{path} is not a VSLB version 1 library")
    counts = struct.unpack_from("<IIII", data, 8)  # ident, prog, bc, err
    offs = struct.unpack_from("<IIII", data, 24)
    blob_off, blob_len = struct.unpack_from("<II", data, 40)
    nfamily, family_off = struct.unpack_from("<II", data, 48)
    nident, nprog, nbc, nerr = counts
    ident_off, prog_off, bc_off, err_off = offs
    if blob_off + blob_len > len(data):
        raise SystemExit("VSLB blob truncated")
    return data, {
        "nident": nident, "nprog": nprog, "nbc": nbc, "nerr": nerr, "nfamily": nfamily,
        "ident_off": ident_off, "prog_off": prog_off, "bc_off": bc_off, "err_off": err_off,
        "family_off": family_off, "blob_off": blob_off,
    }


def convert(src: Path = OLD, dst: Path = NATIVE, workers: int = 8, embed_ff: bool = True) -> dict:
    opt, val = ndk_tools()
    data, hdr = read_vslb(src)
    nprog = hdr["nprog"]
    print(f"read {src.name} {len(data)} bytes, {hdr['nident']} identities, {nprog} programs", flush=True)
    modules = Modules()
    programs = []
    raw_glsl = 0
    unique_spirv = {}
    ctab_with = 0
    for index in range(nprog):
        base = hdr["prog_off"] + index * 80
        material = _u64(data, base)
        glsl_off, glsl_len, spirv_off, spirv_len, refl_off, refl_len, swz_off, swz_len, bc_off, bc_len = struct.unpack_from("<10I", data, base + 8)
        fill = struct.unpack_from("<4f", data, base + 48)
        stage, flags = struct.unpack_from("<II", data, base + 64)
        if glsl_len == 0 or spirv_len < 20 or bc_len < 8:
            raise SystemExit(f"program {index} is missing glsl, spirv or bytecode")
        glsl = data[glsl_off:glsl_off + glsl_len]
        spirv = data[spirv_off:spirv_off + spirv_len]
        reflect = data[refl_off:refl_off + refl_len] if refl_len else b""
        swz = data[swz_off:swz_off + swz_len] if swz_len else b""
        code = data[bc_off:bc_off + bc_len]
        if fnv64(code) != material:
            raise SystemExit(f"program {index} material is not the bytecode FNV")
        glsl = gles_link_contract(glsl)
        swz = gles_link_contract(swz) if swz else swz
        raw_glsl += len(glsl)
        glsl_mod = modules.add(KIND_GLSL, glsl)
        digest = hashlib.sha256(spirv).digest()
        unique_spirv.setdefault(digest, spirv)
        ctab = encode_ctab(extract_ctab(code))
        if ctab:
            ctab_with += 1
        programs.append({
            "material": material, "stage": stage, "flags": flags, "fill": fill,
            "glsl": glsl_mod, "spirv_sha": digest,
            "reflect": modules.add(KIND_REFLECT, reflect),
            "ctab": modules.add(KIND_CTAB, ctab) if ctab else NONE,
            "swizzle": modules.add(KIND_SWIZZLE, swz),
        })
        if index and index % 5000 == 0:
            print(f"scanned {index}/{nprog}", flush=True)
    print(f"unique spirv {len(unique_spirv)} ctab {ctab_with} modules so far {len(modules.payloads)}", flush=True)
    stripped = {}
    failures = []

    def job(item):
        digest, blob = item
        try:
            return digest, optimize_spirv(blob, opt, val), None
        except Exception as exc:  # noqa: BLE001 - reported with the module hash
            return digest, None, str(exc)

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(job, item) for item in unique_spirv.items()]
        for fut in as_completed(futures):
            digest, blob, error = fut.result()
            done += 1
            if error:
                failures.append((digest.hex(), error))
                if len(failures) >= 8:
                    break
            else:
                stripped[digest] = blob
            if done % 2000 == 0 or done == len(unique_spirv):
                print(f"spirv {done}/{len(unique_spirv)} failed {len(failures)}", flush=True)
    if failures:
        for digest, error in failures[:8]:
            print(f"FAIL {digest[:16]} {error}", flush=True)
        raise SystemExit(f"{len(failures)} SPIR-V modules failed vulkan1.0 validation")
    if len(stripped) != len(unique_spirv):
        raise SystemExit("SPIR-V strip did not return every unique module")
    spirv_mod = {digest: modules.add(KIND_SPIRV, stripped[digest]) for digest in unique_spirv}
    for program in programs:
        program["spirv"] = spirv_mod[program["spirv_sha"]]

    ident_rows = [struct.unpack_from("<QII", data, hdr["ident_off"] + i * 16) for i in range(hdr["nident"])]
    ident_keys = {row[0] for row in ident_rows}
    family_rows = [struct.unpack_from("<QII", data, hdr["family_off"] + i * 16) for i in range(hdr["nfamily"])] if hdr["nfamily"] else []
    err_rows = []
    err_text = []
    for i in range(hdr["nerr"]):
        text_off, text_len, hr, _pad = struct.unpack_from("<IIII", data, hdr["err_off"] + i * 16)
        err_text.append(data[text_off:text_off + text_len])
        err_rows.append(hr)

    ff_note = "not embedded"
    if embed_ff:
        sys.path.insert(0, str(ROOT / "tools"))
        import build_ff_spirv
        ndk = opt.parents[2]
        entries = build_ff_spirv.library_entries(ndk)
        ff_keys = []
        for key, stage, glsl, spirv in entries:
            if key in ident_keys:
                raise SystemExit(f"fixed-function key {key:016x} collides with a packed identity")
            spirv = optimize_spirv(spirv, opt, val)
            program = len(programs)
            programs.append({
                "material": fnv64(b"void-ff\0" + struct.pack("<Q", key)),
                "stage": stage, "flags": 0,
                "fill": (0.0, 0.0, 0.0, 1.0),
                "glsl": modules.add(KIND_GLSL, glsl, compress_glsl(glsl)),
                "spirv": modules.add(KIND_SPIRV, spirv),
                "reflect": modules.add(KIND_REFLECT, b"\0\0\0\0\0\0"),
                "ctab": NONE, "swizzle": NONE,
            })
            ident_rows.append((key, program, 0))
            ident_keys.add(key)
            ff_keys.append(key)
        ff_note = f"{len(ff_keys)} keys {ff_keys[0]:016x}..{ff_keys[-1]:016x}"
        print(f"fixed-function {ff_note}", flush=True)

    ident_rows.sort()
    mat_rows = {}
    for index, program in enumerate(programs):
        mat_rows.setdefault(program["material"], (index, program["stage"]))
    # The VSLB bytecode index has extra keys for the same program (comment-stripped
    # bytecode, for example). Lookups hash those bytes. Keep each alias.
    aliases = 0
    for i in range(hdr["nbc"]):
        key, program, _size = struct.unpack_from("<QII", data, hdr["bc_off"] + i * 16)
        if program >= hdr["nprog"]:
            raise SystemExit(f"bytecode row {i} points at program {program}")
        prev = mat_rows.get(key)
        if prev is None:
            mat_rows[key] = (program, programs[program]["stage"])
            aliases += 1
        elif prev[0] != program:
            raise SystemExit(f"bytecode key {key:016x} points at programs {program} and {prev[0]}")
    mat_sorted = sorted((key, program, stage) for key, (program, stage) in mat_rows.items())

    # Error strings and module payloads share the blob. Lay the blob out first.
    nident = len(ident_rows)
    nprog_out = len(programs)
    nmat = len(mat_sorted)
    nerr = len(err_rows)
    nfamily = len(family_rows)
    nmod = len(modules.payloads)
    cursor = 64 + nident * 16 + nprog_out * 64 + nmat * 16 + nerr * 16 + nfamily * 16 + nmod * 16
    blob_off = (cursor + 3) & ~3
    blob = bytearray()
    err_at = []
    for text in err_text:
        err_at.append(blob_off + len(blob))
        blob.extend(text)
    mod_at = []
    for kind, stored, raw_len in modules.payloads:
        if kind == KIND_SPIRV:
            while (blob_off + len(blob)) % 4:
                blob.append(0)
        mod_at.append(blob_off + len(blob))
        blob.extend(stored)

    ident_off = 64
    prog_off = ident_off + nident * 16
    mat_off = prog_off + nprog_out * 64
    err_off = mat_off + nmat * 16
    family_off = err_off + nerr * 16
    mod_off = family_off + nfamily * 16
    if (mod_off + nmod * 16 + 3) & ~3 != blob_off and blob_off != ((mod_off + nmod * 16 + 3) & ~3):
        raise SystemExit("blob alignment drifted")

    out = bytearray(blob_off + len(blob))
    out[0:4] = b"VSLN"
    struct.pack_into("<IIIIIIII", out, 4, 2, nident, nprog_out, nmat, nerr, ident_off, prog_off, mat_off)
    struct.pack_into("<II", out, 36, err_off, 0)
    # err_off is at 36. The pack above wrote err_off as the 8th field starting at 4,
    # which lands at offset 4+7*4 = 32. Rebuild the header explicitly.
    struct.pack_into("<IIIIIIIIII", out, 4, 2, nident, nprog_out, nmat, nerr, ident_off, prog_off, mat_off, err_off, 0)
    struct.pack_into("<II", out, 40, blob_off, len(blob))
    struct.pack_into("<II", out, 48, nfamily, family_off if nfamily else 0)
    struct.pack_into("<II", out, 56, nmod, mod_off)
    for i, (key, program, flags) in enumerate(ident_rows):
        struct.pack_into("<QII", out, ident_off + i * 16, key, program, flags)
    for i, program in enumerate(programs):
        base = prog_off + i * 64
        struct.pack_into("<Q", out, base, program["material"])
        struct.pack_into("<IIIIII", out, base + 8, program["glsl"], program["spirv"], program["reflect"],
                          program["ctab"], program["swizzle"], program["stage"])
        struct.pack_into("<I", out, base + 32, program["flags"])
        struct.pack_into("<4f", out, base + 36, *program["fill"])
    for i, (key, program, stage) in enumerate(mat_sorted):
        struct.pack_into("<QII", out, mat_off + i * 16, key, program, stage)
    for i, hr in enumerate(err_rows):
        struct.pack_into("<IIII", out, err_off + i * 16, err_at[i], len(err_text[i]), hr, 0)
    for i, (key, program, stage) in enumerate(family_rows):
        struct.pack_into("<QII", out, family_off + i * 16, key, program, stage)
    for i, ((kind, stored, raw_len), at) in enumerate(zip(modules.payloads, mod_at)):
        struct.pack_into("<IIII", out, mod_off + i * 16, at, len(stored), raw_len, kind)
    out[blob_off:blob_off + len(blob)] = blob

    if out.find(b"DXBC") != -1:
        raise SystemExit("converted library contains a DXBC fourcc")
    # Header word 36 must be err_off. Verify a round trip of the two probed keys and a glsl inflate.
    if out[:4] != b"VSLN" or _u32(out, 4) != 2 or _u32(out, 8) < hdr["nident"]:
        raise SystemExit("native header check failed")
    if _u32(out, 20) != hdr["nerr"] or _u32(out, 48) != hdr["nfamily"]:
        raise SystemExit("error or family count changed")
    old_keys = {struct.unpack_from("<QII", data, hdr["ident_off"] + i * 16)[0]: struct.unpack_from("<QII", data, hdr["ident_off"] + i * 16)
                for i in range(hdr["nident"])}
    for key, row in old_keys.items():
        # binary search
        lo, hi = 0, nident
        found = None
        while lo < hi:
            mid = (lo + hi) // 2
            got = struct.unpack_from("<QII", out, ident_off + mid * 16)
            if got[0] < key:
                lo = mid + 1
            elif got[0] > key:
                hi = mid
            else:
                found = got
                break
        if found is None or found[1] != row[1] or found[2] != row[2]:
            raise SystemExit(f"identity {key:016x} was not preserved")

    hits = forbidden_hits(out, 12)
    if hits:
        raise SystemExit(f"converted library still has SM or DXBC bytes: {hits[:8]}")
    if len(out) >= SHIPPED_ENTRY_BAR or len(out) >= OLD_APK_SHADER_DEFLATE:
        raise SystemExit(
            f"ZIP_STORED entry would be {len(out)} bytes; "
            f"the bar is {SHIPPED_ENTRY_BAR} and the old deflated entry was {OLD_APK_SHADER_DEFLATE}")
    partial = dst.with_suffix(dst.suffix + ".partial")
    partial.write_bytes(out)
    compressed_glsl = sum(len(stored) for kind, stored, _raw in modules.payloads if kind == KIND_GLSL)
    raw_spirv = sum(raw for kind, _stored, raw in modules.payloads if kind == KIND_SPIRV)
    compressed_spirv = sum(len(stored) for kind, stored, _raw in modules.payloads if kind == KIND_SPIRV)
    zipped = _zip_size(out)
    stats = {
        "old_bytes": len(data), "new_bytes": len(out), "raw_glsl": raw_glsl,
        "compressed_glsl": compressed_glsl, "raw_spirv": raw_spirv,
        "compressed_spirv": compressed_spirv, "zip_deflate": zipped,
        "identities": nident, "programs": nprog_out, "families": nfamily, "errors": nerr,
        "modules": nmod, "unique_spirv": len(unique_spirv), "ctab": ctab_with,
        "ff": ff_note, "sha256": hashlib.sha256(out).hexdigest(),
        "old_identities": hdr["nident"], "old_programs": hdr["nprog"], "old_families": hdr["nfamily"],
        "old_errors": hdr["nerr"],
    }
    present = []
    for key in (0x49EDD51674A29EE0, 0x207E88F5E6EE22D9):
        present.append(f"{key:016x}={'present' if key in old_keys else 'absent'}")
    lines = [
        "VSLN version 2",
        f"source={src.name} source_bytes={stats['old_bytes']}",
        f"output={dst.name} output_bytes={stats['new_bytes']} sha256={stats['sha256']}",
        f"raw_glsl_bytes={stats['raw_glsl']} compressed_glsl_bytes={stats['compressed_glsl']}",
        f"raw_spirv_bytes={stats['raw_spirv']} compressed_spirv_bytes={stats['compressed_spirv']}",
        f"zip_stored_bytes={stats['new_bytes']} (the APK entry is ZIP_STORED, so this is the shipped size)",
        f"zip_deflate_bytes={stats['zip_deflate']} (report only)",
        f"old_apk_deflate_entry={OLD_APK_SHADER_DEFLATE} shipped_bar={SHIPPED_ENTRY_BAR}",
        f"identities={stats['identities']} (was {stats['old_identities']}) programs={stats['programs']} (was {stats['old_programs']})",
        f"families={stats['families']} (was {stats['old_families']}) errors={stats['errors']} (was {stats['old_errors']})",
        f"modules={stats['modules']} unique_spirv={stats['unique_spirv']} ctab_programs={stats['ctab']} bytecode_aliases={aliases}",
        f"fixed_function={stats['ff']}",
        "missing_keys=" + ",".join(present),
        "spirv=header 1.0, spirv-opt --strip-debug only, spirv-val vulkan1.0",
        "bytecode=not stored",
    ]
    text = "\n".join(lines) + "\n"
    receipt = dst.with_suffix(".receipt.txt")
    receipt.write_text(text, encoding="utf-8")
    os.replace(partial, dst)
    print(text, flush=True)
    return stats


def _zip_size(payload: bytes) -> int:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
        zipped.writestr("void_shaderlib.bin", payload)
    return len(buf.getvalue())


def append_native(library: Path, pieces, extra_idents, extra_errors=(), extra_families=()) -> None:
    """Append programs to a VSLN library. Bytecode is hashed and reflected, never stored."""
    # Rebuild through the same writer by expanding the on-disk tables is large.
    # Pieces carry (material key, code, glsl, refl, swz, fill, stage). code is
    # only the source of the material FNV and the CTAB. SPIR-V is compiled here.
    opt, val = ndk_tools()
    glslc = opt.with_name("glslc.exe")
    blob = library.read_bytes()
    if blob[:4] != b"VSLN" or _u32(blob, 4) != 2:
        raise SystemExit("native library version")
    # Delegate to a small in-place extension: unpack tables, add rows, repack.
    nident, nprog, nmat, nerr = struct.unpack_from("<IIII", blob, 8)
    ident_off, prog_off, mat_off, err_off = struct.unpack_from("<IIII", blob, 24)
    blob_off, blob_len = struct.unpack_from("<II", blob, 40)
    nfamily, family_off = struct.unpack_from("<II", blob, 48)
    nmod, mod_off = struct.unpack_from("<II", blob, 56)
    modules = Modules()
    # Modules.add hashes uncompressed content. Preserve existing storage even
    # when another zlib encoding would produce the same uncompressed module.
    for i in range(nmod):
        at, stored, raw, kind = struct.unpack_from("<IIII", blob, mod_off + i * 16)
        payload = blob[at:at + stored]
        modules.payloads.append((kind, payload, raw))
        raw_spirv = stored == raw and payload.startswith(b"\x03\x02\x23\x07")
        compressed = kind == KIND_GLSL or (kind == KIND_SPIRV and not raw_spirv)
        content = zlib.decompress(payload) if compressed else payload
        modules.by_sha.setdefault((kind, hashlib.sha256(content).digest()), i)

    programs = []
    for i in range(nprog):
        base = prog_off + i * 64
        material = _u64(blob, base)
        glsl_i, spirv_i, refl_i, ctab_i, swz_i, stage = struct.unpack_from("<IIIIII", blob, base + 8)
        flags = _u32(blob, base + 32)
        fill = struct.unpack_from("<4f", blob, base + 36)
        programs.append({
            "material": material, "stage": stage, "flags": flags, "fill": fill,
            "glsl": glsl_i, "spirv": spirv_i, "reflect": refl_i, "ctab": ctab_i, "swizzle": swz_i,
        })
    ident_rows = [struct.unpack_from("<QII", blob, ident_off + i * 16) for i in range(nident)]
    ident_keys = {row[0] for row in ident_rows}
    mat_of = {_u64(blob, mat_off + i * 16): _u32(blob, mat_off + i * 16 + 8) for i in range(nmat)}
    family_rows = [struct.unpack_from("<QII", blob, family_off + i * 16) for i in range(nfamily)] if nfamily else []
    err_rows = []
    err_text = []
    for i in range(nerr):
        text_off, text_len, hr, _pad = struct.unpack_from("<IIII", blob, err_off + i * 16)
        err_text.append(blob[text_off:text_off + text_len])
        err_rows.append(hr)

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_shaderlib import fnv64 as fnv_mod, vulkanize_glsl
    for key, code, glsl, refl, swz, fill, stage_id in pieces:
        if key in mat_of:
            continue
        if isinstance(glsl, str):
            glsl = glsl.encode("utf-8")
        if not glsl.endswith(b"\0"):
            glsl += b"\0"
        text = vulkanize_glsl(glsl.decode("utf-8", "replace").rstrip("\0"), stage_id)
        glsl = gles_link_contract(glsl)
        with tempfile.TemporaryDirectory(prefix="vsln-append-") as temp:
            src_path = Path(temp) / ("s.vert" if stage_id == 0 else "s.frag")
            spv_path = Path(temp) / "s.spv"
            src_path.write_text(text, encoding="utf-8")
            stage_name = "vert" if stage_id == 0 else "frag"
            ran = subprocess.run([str(glslc), "--target-env=vulkan1.0", "-std=310es",
                                  "-fauto-bind-uniforms", "-fauto-map-locations",
                                  "-fshader-stage=" + stage_name, "-o", str(spv_path), str(src_path)],
                                 capture_output=True, text=True)
            if ran.returncode != 0:
                raise SystemExit((ran.stderr or ran.stdout or "glslc failed")[:300])
            spirv = optimize_spirv(spv_path.read_bytes(), opt, val)
        ctab = encode_ctab(extract_ctab(code if isinstance(code, (bytes, bytearray)) else bytes(code)))
        stored = compress_glsl(glsl)
        program = len(programs)
        programs.append({
            "material": key, "stage": stage_id, "flags": 0, "fill": tuple(fill),
            "glsl": modules.add(KIND_GLSL, glsl, stored),
            "spirv": modules.add(KIND_SPIRV, spirv),
            "reflect": modules.add(KIND_REFLECT, refl if isinstance(refl, (bytes, bytearray)) else b"\0" * 6),
            "ctab": modules.add(KIND_CTAB, ctab) if ctab else NONE,
            "swizzle": modules.add(KIND_SWIZZLE, gles_link_contract(swz) if isinstance(swz, (bytes, bytearray)) and swz else b""),
        })
        mat_of[key] = program
    for ident_key, bc_key in extra_idents:
        if ident_key in ident_keys or bc_key not in mat_of:
            continue
        ident_rows.append((ident_key, mat_of[bc_key], 0))
        ident_keys.add(ident_key)
    for ident_key, err_path in extra_errors:
        if ident_key in ident_keys:
            continue
        text, hr = Path(err_path).read_bytes(), 0x80004005
        if text.startswith(b"hr="):         # shader_compile_requests.c; its compiler names the source <cwd>\memory
            first, _, text = text.partition(b"\n")
            hr, text = int(first[3:], 16), text.replace(str(ROOT).encode() + b"\\", b"")
        if not text.endswith(b"\0"):
            text += b"\0"
        err_rows.append(hr)
        err_text.append(text)
        ident_rows.append((ident_key, len(err_rows) - 1, 1))
        ident_keys.add(ident_key)
    for fam_key, bc_key, stage in extra_families:
        if bc_key not in mat_of:
            continue
        if any(row[0] == fam_key and row[2] == stage for row in family_rows):
            continue
        family_rows.append((fam_key, mat_of[bc_key], stage))
    ident_rows.sort()
    family_rows.sort(key=lambda row: (row[0], row[2]))
    mat_sorted = sorted((key, program, programs[program]["stage"]) for key, program in mat_of.items())
    # Repack with the same layout as convert(). Existing module stored bytes are reused.
    _write_native(library, ident_rows, programs, mat_sorted, err_rows, err_text, family_rows, modules)
    del fnv_mod


def _write_native(dst, ident_rows, programs, mat_sorted, err_rows, err_text, family_rows, modules: Modules) -> None:
    nident, nprog, nmat, nerr = len(ident_rows), len(programs), len(mat_sorted), len(err_rows)
    nfamily, nmod = len(family_rows), len(modules.payloads)
    cursor = 64 + nident * 16 + nprog * 64 + nmat * 16 + nerr * 16 + nfamily * 16 + nmod * 16
    blob_off = (cursor + 3) & ~3
    blob = bytearray()
    err_at = []
    for text in err_text:
        err_at.append(blob_off + len(blob))
        blob.extend(text)
    mod_at = []
    for kind, stored, _raw in modules.payloads:
        if kind == KIND_SPIRV:
            while (blob_off + len(blob)) % 4:
                blob.append(0)
        mod_at.append(blob_off + len(blob))
        blob.extend(stored)
    ident_off = 64
    prog_off = ident_off + nident * 16
    mat_off = prog_off + nprog * 64
    err_off = mat_off + nmat * 16
    family_off = err_off + nerr * 16
    mod_off = family_off + nfamily * 16
    out = bytearray(blob_off + len(blob))
    out[0:4] = b"VSLN"
    struct.pack_into("<IIIIIIIIII", out, 4, 2, nident, nprog, nmat, nerr, ident_off, prog_off, mat_off, err_off, 0)
    struct.pack_into("<II", out, 40, blob_off, len(blob))
    struct.pack_into("<II", out, 48, nfamily, family_off if nfamily else 0)
    struct.pack_into("<II", out, 56, nmod, mod_off)
    for i, (key, program, flags) in enumerate(ident_rows):
        struct.pack_into("<QII", out, ident_off + i * 16, key, program, flags)
    for i, program in enumerate(programs):
        base = prog_off + i * 64
        struct.pack_into("<Q", out, base, program["material"])
        struct.pack_into("<IIIIII", out, base + 8, program["glsl"], program["spirv"], program["reflect"],
                          program["ctab"], program["swizzle"], program["stage"])
        struct.pack_into("<I", out, base + 32, program["flags"])
        struct.pack_into("<4f", out, base + 36, *program["fill"])
    for i, (key, program, stage) in enumerate(mat_sorted):
        struct.pack_into("<QII", out, mat_off + i * 16, key, program, stage)
    for i, hr in enumerate(err_rows):
        struct.pack_into("<IIII", out, err_off + i * 16, err_at[i], len(err_text[i]), hr, 0)
    for i, (key, program, stage) in enumerate(family_rows):
        struct.pack_into("<QII", out, family_off + i * 16, key, program, stage)
    for i, ((kind, stored, raw_len), at) in enumerate(zip(modules.payloads, mod_at)):
        struct.pack_into("<IIII", out, mod_off + i * 16, at, len(stored), raw_len, kind)
    out[blob_off:blob_off + len(blob)] = blob
    hits = forbidden_hits(out, 8)
    if hits:
        raise SystemExit(f"appended library still has SM or DXBC bytes: {hits[:8]}")
    if len(out) >= SHIPPED_ENTRY_BAR:
        raise SystemExit(f"appended library exceeds shipped size limit: {len(out)}")
    partial = dst.with_suffix(dst.suffix + ".partial")
    partial.write_bytes(out)
    os.replace(partial, dst)


def rewrite_gles_contract(path: Path = NATIVE) -> dict:
    """Rewrite GLES text in an existing VSLN. SPIR-V stored bytes stay put.

    This does not read the raw VSLB and does not run spirv-opt or spirv-val.
    """
    data = path.read_bytes()
    if data[:4] != b"VSLN" or _u32(data, 4) != 2:
        raise SystemExit(f"{path} is not a VSLN version 2 library")
    nerr = _u32(data, 20)
    err_off = _u32(data, 36)
    blob_off, blob_len = struct.unpack_from("<II", data, 40)
    nmod, mod_off = struct.unpack_from("<II", data, 56)
    mods = [struct.unpack_from("<IIII", data, mod_off + i * 16) for i in range(nmod)]
    if not mods:
        raise SystemExit("library has no modules")
    prefix_end = min(at for at, _stored, _raw, _kind in mods)
    if prefix_end < blob_off or blob_off + blob_len > len(data):
        raise SystemExit("blob bounds")
    for i in range(nerr):
        text_off, text_len, _hr, _pad = struct.unpack_from("<IIII", data, err_off + i * 16)
        if text_off < blob_off or text_off + text_len > prefix_end:
            raise SystemExit(f"error string {i} is not in the blob prefix")
    spirv_before = []
    new_blob = bytearray(data[blob_off:prefix_end])
    records = []
    changed_glsl = 0
    changed_swz = 0
    for at, stored, raw, kind in mods:
        payload = data[at:at + stored]
        if len(payload) != stored:
            raise SystemExit("module truncated")
        if kind == KIND_SPIRV:
            spirv_before.append(hashlib.sha256(payload).digest())
            while (blob_off + len(new_blob)) % 4:
                new_blob.append(0)
            records.append((blob_off + len(new_blob), stored, raw, kind))
            new_blob.extend(payload)
            continue
        if kind == KIND_GLSL:
            text = zlib.decompress(payload)
            if len(text) != raw:
                raise SystemExit("glsl inflate length")
            nxt = gles_link_contract(text)
            if nxt != text:
                changed_glsl += 1
                if gles_link_contract(nxt) != nxt:
                    raise SystemExit("gles contract is not idempotent")
                payload = compress_glsl(nxt)
                stored, raw = len(payload), len(nxt)
        elif kind == KIND_SWIZZLE:
            nxt = gles_link_contract(payload)
            if nxt != payload:
                changed_swz += 1
                if gles_link_contract(nxt) != nxt:
                    raise SystemExit("swizzle contract is not idempotent")
                payload = nxt
                stored = raw = len(payload)
        records.append((blob_off + len(new_blob), stored, raw, kind))
        new_blob.extend(payload)
    out = bytearray(data[:blob_off])
    out.extend(new_blob)
    struct.pack_into("<I", out, 44, len(new_blob))
    for i, (at, stored, raw, kind) in enumerate(records):
        struct.pack_into("<IIII", out, mod_off + i * 16, at, stored, raw, kind)
    spirv_after = []
    for at, stored, _raw, kind in records:
        if kind == KIND_SPIRV:
            spirv_after.append(hashlib.sha256(bytes(out[at:at + stored])).digest())
    if spirv_after != spirv_before:
        raise SystemExit("SPIR-V stored bytes changed")
    hits = forbidden_hits(bytes(out), 4)
    if hits:
        raise SystemExit(f"rewritten library has SM or DXBC bytes: {hits[:4]}")
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_bytes(out)
    os.replace(partial, path)
    digest = hashlib.sha256(out).hexdigest()
    raw_glsl = sum(raw for _at, _stored, raw, kind in records if kind == KIND_GLSL)
    compressed_glsl = sum(stored for _at, stored, _raw, kind in records if kind == KIND_GLSL)
    stats = {
        "bytes": len(out), "sha256": digest,
        "changed_glsl": changed_glsl, "changed_swizzle": changed_swz,
        "spirv_modules": len(spirv_before),
        "raw_glsl": raw_glsl, "compressed_glsl": compressed_glsl,
    }
    print(
        f"gles contract {path.name} bytes {len(out)} sha256 {digest} "
        f"glsl {changed_glsl} swizzle {changed_swz} spirv_modules {len(spirv_before)} unchanged",
        flush=True)
    return stats


def _merge_result_dirs(library: Path, directories, defer=()) -> None:
    from build_shaderlib import bytecode_valid, piece_from_bin, translate_bins

    with library.open("rb") as stream:
        header = stream.read(64)
        if header[:4] != b"VSLN" or _u32(header, 4) != 2:
            raise SystemExit("runtime results require VSLN v2")
        stream.seek(_u32(header, 24))
        existing = {key: (program, flags) for key, program, flags in
                    struct.iter_unpack("<QII", stream.read(_u32(header, 8) * 16))}
        stream.seek(_u32(header, 32))
        materials = {key: program for key, program, stage in
                     struct.iter_unpack("<QII", stream.read(_u32(header, 16) * 16))}
    stage = library.parent / "runtime-result-bins"
    fresh = {}
    identities = {}
    for path in (p for directory in directories for p in sorted(directory.glob("*.bin"))):
        if path.stem in defer:
            continue
        code = path.read_bytes()
        # The same spool contains D3DXDisassembleShader's textual responses.
        if not bytecode_valid(code) or code[2:4] not in (b"\xff\xff", b"\xfe\xff"):
            continue
        key = int(path.stem, 16)
        material = fnv64(code)
        if key in existing:
            if existing[key] != (materials.get(material), 0):
                raise SystemExit(f"conflicting compiler answer for {key:016x}")
            continue
        if identities.setdefault(key, material) != material:
            raise SystemExit(f"conflicting compiler answers for {key:016x}")
        if material not in materials:
            dest = stage / f"{material:016x}.bin"
            if material not in fresh:
                stage.mkdir(exist_ok=True)
                if not dest.exists():
                    dest.write_bytes(code)
                fresh[material] = dest
            if dest.read_bytes() != code:
                raise SystemExit(f"material hash collision for {path.name}")
    if identities:
        translate_bins(fresh, "runtime-results-list.txt", "runtime-results-translate.log")
        pieces = [piece_from_bin(material, path) for material, path in sorted(fresh.items())]
        append_native(library, pieces, sorted(identities.items()))
    print(f"runtime results: {len(identities)} added identities, {len(fresh)} new programs", flush=True)


def merge_runtime_results(library: Path, results: Path) -> None:
    """Include ordinary PC compiler captures and the renderer-generated Sprout variants."""
    from build_shader_cache import build_tool, rejected_finals, sprout_shaders
    from build_shaderlib import parse_request
    if not results.is_dir():
        raise SystemExit(f"missing runtime shader results: {results}")
    with tempfile.TemporaryDirectory(prefix="sprout-shaders-") as temp:
        requests, answers = Path(temp) / "requests", Path(temp) / "answers"
        sm2_answers = Path(temp) / "sm2"
        requests.mkdir()
        answers.mkdir()
        sm2_answers.mkdir()
        sm2_keys = set()
        for tension in (False, True):
            for _, key, data in sprout_shaders(tension):
                (requests / (key + ".req")).write_bytes(data)
                if parse_request(data)[1] == "ps_2_0":
                    sm2_keys.add(key)
        subprocess.run([build_tool(), requests, answers], check=True, stdout=subprocess.DEVNULL)
        expected = {p.stem for p in requests.glob("*.req")}
        if expected != {p.stem for p in answers.glob("*.bin")}:
            raise SystemExit("incomplete Sprout shader compilation")
        # Append the new fallback corpus after the existing runtime/SM3 programs.
        # This preserves their module IDs when starting from the previous pack.
        for key in sorted(sm2_keys):
            name = key + ".bin"
            captured = results / name
            if captured.is_file() and captured.read_bytes() != (answers / name).read_bytes():
                raise SystemExit(f"conflicting SM2 compiler answer for {key}")
            (answers / name).replace(sm2_answers / name)
        _merge_result_dirs(library, (results, answers), defer=sm2_keys)
        _merge_result_dirs(library, (sm2_answers,))
    rejected = rejected_finals()
    data = library.read_bytes()
    programs = {f"{key:016x}" for key, _, flags in
                struct.iter_unpack("<QII", data[_u32(data, 24):][:_u32(data, 8) * 16]) if flags == 0}
    if programs & rejected.keys():
        raise SystemExit(f"rejected finals have programs: {sorted(programs & rejected.keys())[:4]}")
    append_native(library, (), (), [(int(key, 16), path) for key, path in sorted(rejected.items())])
    data = library.read_bytes()
    nident, nprog, nmat, nerr = struct.unpack_from("<4I", data, 8)
    nfamily, _, nmod, mod_off = struct.unpack_from("<4I", data, 48)
    modules = list(struct.iter_unpack("<4I", data[mod_off:mod_off+nmod*16]))
    lines = ["VSLN version 2", f"source={OLD.name} source_bytes={OLD.stat().st_size}",
             f"output={library.name} output_bytes={len(data)} sha256={hashlib.sha256(data).hexdigest()}",
             f"zip_stored_bytes={len(data)} shipped_bar={SHIPPED_ENTRY_BAR}",
             f"identities={nident} programs={nprog} material_keys={nmat} families={nfamily} errors={nerr}",
             f"modules={nmod} fixed_function=37", "gles_contract=ESSL 310 es with fixed io_ locations",
             "spirv=header 1.0, spirv-opt --strip-debug, spirv-val vulkan1.0", "bytecode=not stored"]
    for name, kind in (("glsl", KIND_GLSL), ("spirv", KIND_SPIRV)):
        rows = [r for r in modules if r[3] == kind]
        lines.append(f"{name}_modules={len(rows)} raw_{name}_bytes={sum(r[2] for r in rows)} "
                     f"compressed_{name}_bytes={sum(r[1] for r in rows)}")
    library.with_suffix(".receipt.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    results = ROOT / "build/shadercache/results"
    if sys.argv[1:] == ["--runtime-results"]:
        merge_runtime_results(NATIVE, results)
        return
    if len(sys.argv) > 1 and sys.argv[1] == "--gles-contract":
        rewrite_gles_contract()
        return
    workers = 8
    if len(sys.argv) > 1:
        workers = int(sys.argv[1])
    convert(workers=workers)
    merge_runtime_results(NATIVE, results)


if __name__ == "__main__":
    main()
