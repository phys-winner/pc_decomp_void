"""Common-library decision for The Void 2009 and Tension 2008.

tools/measure_common_lib.py compares the translation units build_android.py
compiles. A lifted module is shared only when every transformed source, every
header and the compile flags match. That measurement found no such module, and
the host objects that are edition-neutral are too small to pay for a second
DSO. This module therefore does not build libvoid_common.so.

Every engine build and the packager call prepare() / validate_package(), which
transform the current sources again and compare them to the measurement
manifests. A mismatch stops the build. Engine PGO profiles are not reused
across editions; there is no common profile because there is no common library.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = "libvoid_common.so"
REPORT_DIR = Path(os.environ.get("VOID_COMMON_REPORT_DIR", ROOT / "build/common-measure"))
REPORT = REPORT_DIR / "report.json"
BANNED = ("mojoshader", "d3dxcompiler", "dxvk", "libvoid_common.so")
EDITIONS = {"2009": None, "2008": "tension"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def strip_shared(text: bytes) -> bytes:
    """Generated files stay whole. Function extraction is not a common library."""
    return text


def load_report() -> dict:
    if not REPORT.is_file():
        raise SystemExit("common-library measurement is missing; run python -B tools/measure_common_lib.py --jobs 4")
    return json.loads(REPORT.read_text(encoding="utf-8"))


def manifest_path(edition: str) -> Path:
    if edition not in EDITIONS:
        raise SystemExit(f"unknown edition {edition}")
    return REPORT_DIR / f"manifest-{edition}.json"


def load_manifest(edition: str) -> dict:
    path = manifest_path(edition)
    if not path.is_file():
        raise SystemExit(f"{path} is missing; run python -B tools/measure_common_lib.py --jobs 4")
    return json.loads(path.read_text(encoding="utf-8"))


def rejection(left_files: dict, right_files: dict, left_headers: dict, right_headers: dict,
              flags_equal: bool) -> str | None:
    """None when a whole module may join. File names are the transformed-source digests."""
    if not flags_equal:
        return "compile flags differ"
    if set(left_headers) != set(right_headers) or any(
            left_headers[name] != right_headers[name] for name in left_headers):
        missing = sorted(set(left_headers) ^ set(right_headers))
        differ = sorted(name for name in set(left_headers) & set(right_headers)
                        if left_headers[name] != right_headers[name])
        return "headers differ: " + ", ".join((missing or differ)[:4])
    if set(left_files) != set(right_files) or any(
            left_files[name] != right_files[name] for name in left_files):
        missing = sorted(set(left_files) ^ set(right_files))
        differ = sorted(name for name in set(left_files) & set(right_files)
                        if left_files[name] != right_files[name])
        return "transformed sources differ: " + ", ".join((missing or differ)[:4])
    if not left_files:
        return "module has no sources"
    return None


def _first_mismatch(manifest: dict, edition: str) -> str | None:
    import build_android as ba
    ba.configure_edition(EDITIONS[edition])
    for module, row in sorted(manifest["modules"].items()):
        folder = ba.module_dir(module)
        headers = {path.name: _sha(path.read_bytes()) for path in sorted(folder.glob("*.h"))}
        if headers != row["headers"]:
            names = sorted(set(headers) ^ set(row["headers"])) or sorted(
                name for name in headers if headers[name] != row["headers"].get(name))
            return f"{edition} {module} header {names[0] if names else '?'}"
        for name, digest in sorted(row["files"].items()):
            path = folder / name
            if not path.is_file():
                return f"{edition} {module}/{name} is missing"
            text = ba.transform_generated_bytes(path, path.read_bytes(), True)
            if _sha(text) != digest:
                return f"{edition} {module}/{name} transformed source changed"
    dispatch = manifest.get("dispatch")
    if dispatch:
        # The same bytes drop_unshipped_compiler would compile, hashed by the measurement.
        from measure_common_lib import _dispatch_bytes
        current = _dispatch_bytes(ba)
        if current is None or _sha(current) != dispatch["sha256"]:
            return f"{edition} recomp_dispatch.c changed"
    return None


def recheck_edition(edition: str) -> dict:
    """Transform this edition's generated sources and require the measurement manifest."""
    manifest = load_manifest(edition)
    mismatch = _first_mismatch(manifest, edition)
    if mismatch:
        raise SystemExit(
            "common-library measurement is stale (" + mismatch +
            "); run python -B tools/measure_common_lib.py --jobs 4")
    return manifest


def prepare(args=None) -> dict:
    """Recheck the edition this build compiles. Does not produce a DSO."""
    report = load_report()
    if report.get("decision") != "omit" or report.get("joined_modules"):
        raise SystemExit("common-library measurement no longer says omit; this tree cannot build libvoid_common.so")
    if args is not None and getattr(args, "common", False):
        for edition in EDITIONS:
            recheck_edition(edition)
        print("[common] measurement still omits libvoid_common.so "
              f"({report.get('decision_reason', '')})", flush=True)
        return report
    release = None if args is None else getattr(args, "release", None)
    edition = "2008" if release == "tension" else "2009" if not release else None
    if edition is None:
        raise SystemExit(f"--release {release} has no common-library manifest")
    recheck_edition(edition)
    if args is not None and (getattr(args, "pgo_generate", False) or getattr(args, "monolithic", False)):
        print(f"[common] {edition} is a whole engine; libvoid_common.so is not linked", flush=True)
    else:
        print(f"[common] {edition} matches the measurement; no libvoid_common.so", flush=True)
    return report


def link_inputs(args=None) -> list[str]:
    """No DT_NEEDED entry. Profiling and --monolithic are whole engines too."""
    report = load_report()
    if report.get("decision") != "omit":
        raise SystemExit("refusing to link without a checked common library")
    return []


def recheck_link(link_command, object_text: str, report: dict) -> dict:
    """An edition link carries neither the omitted library nor a shader translator."""
    folded = ("\n".join(str(part) for part in link_command) + "\n" + object_text).lower().replace("\\", "/")
    banned = [name for name in BANNED if name in folded]
    if report.get("decision") != "omit":
        raise SystemExit("link identity requires the measurement decision omit")
    if report.get("joined_modules"):
        raise SystemExit("link identity: a module joined after the decision to omit the library")
    if banned:
        raise SystemExit("link identity failed banned=" + ",".join(banned))
    return {
        "ok": True,
        "decision": "omit",
        "library": None,
        "joined_modules": [],
        "banned_clear": True,
        "compared_modules": len(report.get("modules") or []),
    }


def elf_dynamic(path: Path) -> dict:
    """DT_NEEDED and DT_RUNPATH of a little-endian ELF64 file."""
    data = Path(path).read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError(f"{path}: not a little-endian ELF64 file")
    shoff, = struct.unpack_from("<Q", data, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    sections = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + index * shentsize) for index in range(shnum)]
    dynamic = [item for item in sections if item[1] == 6]
    if len(dynamic) != 1:
        raise ValueError(f"{path}: expected one dynamic section")
    _, _, _, _, offset, size, link, _, _, entsize = dynamic[0]
    _, _, _, _, str_off, str_size, *_ = sections[link]
    dynstr = data[str_off:str_off + str_size]

    def text(at: int) -> str:
        return dynstr[at:dynstr.index(b"\0", at)].decode()

    needed, runpath, soname = [], None, None
    for index in range(size // entsize):
        tag, value = struct.unpack_from("<qQ", data, offset + index * entsize)
        if tag == 0:
            break
        if tag == 1:
            needed.append(text(value))
        elif tag == 14:
            soname = text(value)
        elif tag in (15, 29):
            runpath = text(value)
    return {"needed": needed, "soname": soname, "runpath": runpath}


def validate_package(engines=None, monolithic: bool = False, recheck: bool = True) -> dict:
    """Packager entry. engines maps '2009'/'2008' to a linked library, or omits it.

    The omitted library must not be packed. A linked engine must not DT_NEEDED it.
    recheck transforms both editions against the manifests.
    """
    report = load_report()
    if report.get("decision") != "omit" or report.get("joined_modules"):
        raise ValueError("measurement does not allow omitting libvoid_common.so")
    checked = []
    if recheck:
        for edition in EDITIONS:
            recheck_edition(edition)
            checked.append(edition)
    problems = []
    for edition, engine in (engines or {}).items():
        if engine is None:
            continue
        path = Path(engine)
        if not path.is_file():
            problems.append(f"{edition}: {path} is not a file")
            continue
        info = elf_dynamic(path)
        if LIBRARY in info["needed"]:
            problems.append(f"{edition}: {path.name} DT_NEEDED {LIBRARY}")
        if monolithic and info["needed"] and LIBRARY in info["needed"]:
            problems.append(f"{edition}: monolithic engine needs {LIBRARY}")
    if problems:
        raise ValueError("; ".join(problems))
    manifests = {edition: _sha_file(manifest_path(edition)) for edition in EDITIONS}
    return {
        "library": None,
        "decision": "omit",
        "monolithic": True,
        "checked_editions": checked,
        "manifest_sha256": manifests,
        "report_sha256": _sha_file(REPORT),
        "function_probe_shipped": False,
    }
