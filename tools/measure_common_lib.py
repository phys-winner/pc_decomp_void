"""Measure what tools/build_android.py compiles for 2009 and Tension.

A lifted module joins a common library only when every transformed source, every
header and the compile flags match. A host file joins only when both editions
preprocess and compile to the same object, the object has no void_shims
registration, and it does not define the engine register file. The report is
written before any common library is built.

Usage:
  python -B tools/measure_common_lib.py --jobs 4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

REPORT_DIR = Path(os.environ.get("VOID_COMMON_REPORT_DIR", ROOT / "build/common-measure"))
# One duplicate copy must be at least this large, uncompressed, before a second
# DSO is worth the loader, visibility and packager cost. Chosen before the run.
DUPLICATE_MINIMUM = 16 * 1024 * 1024
RUNTIME_DEFINITIONS = {
    "g_eax", "g_ecx", "g_edx", "g_ebx", "g_esp", "g_ebp", "g_esi", "g_edi",
    "g_mm", "g_st", "g_st_i64", "g_fp_top", "g_flag_k", "g_flag_a", "g_flag_b",
    "g_flag_cf", "g_mem_base", "g_xmm", "g_mxcsr", "g_cur_func",
    "void_lift_trap", "void_resolve",
}
PLAIN_MEMORY_HOST = {"navmesh_native.c", "renderer_region_native.c", "renderer_particle_native.c"}
FF_HOST = {"d3d9_vk.c", "void_vk.c"}

_BA = None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _init_worker(release):
    import build_android as ba
    ba.configure_edition(release)
    global _BA
    _BA = ba


def _transform_one(spec):
    module, name = spec
    path = _BA.module_dir(module) / name
    raw = path.read_bytes()
    try:
        text = _BA.transform_generated_bytes(path, raw, True)
    except Exception as error:
        return {"name": name, "error": f"{type(error).__name__}: {error}"}
    return {"name": name, "sha256": _sha(text), "bytes": len(text), "raw_bytes": len(raw),
            "changed": text != raw}


def _headers(folder: Path) -> list[dict]:
    rows = []
    if not folder.is_dir():
        return rows
    for path in sorted(folder.glob("*.h")):
        data = path.read_bytes()
        rows.append({"name": path.name, "sha256": _sha(data), "bytes": len(data)})
    return rows


def _first_difference(left: bytes, right: bytes) -> dict:
    limit = min(len(left), len(right))
    offset = limit
    step = 1 << 20
    for start in range(0, limit, step):
        block = left[start:start + step]
        other = right[start:start + step]
        if block != other:
            for index, (a, b) in enumerate(zip(block, other)):
                if a != b:
                    offset = start + index
                    break
            break
    sample = left[max(0, offset - 40):offset + 40]
    other = right[max(0, offset - 40):offset + 40]

    def show(data: bytes) -> str:
        text = data.decode("latin-1", errors="replace").replace("\r", "\\r").replace("\n", "\\n")
        return text[:120]

    return {"offset": offset, "left_bytes": len(left), "right_bytes": len(right),
            "left": show(sample), "right": show(other)}


def _transform_file(ba, module: str, name: str) -> bytes:
    path = ba.module_dir(module) / name
    return ba.transform_generated_bytes(path, path.read_bytes(), True)


def _dispatch_bytes(ba) -> bytes | None:
    modules = ba.available_modules()
    own = [m for m in modules if m not in (ba.RELEASE or {}).get("shared_modules", {})]
    if not own:
        return None
    path = ba.module_dir(own[-1]) / "recomp_dispatch.c"
    if not path.is_file():
        return None
    text = ba.transform_generated_bytes(path, path.read_bytes(), True)
    # drop_unshipped_compiler rewrites the Polish table in memory the same way.
    source_name = path.name
    if source_name != "recomp_dispatch.c":
        return text
    raw = text.decode("utf-8", errors="replace")
    if "d3dxcompiler_funcs.h" not in raw:
        return text
    import re
    kept, entries = [], 0
    origin = path.parent
    for line in raw.splitlines(keepends=True):
        if "d3dxcompiler_funcs.h" in line:
            continue
        if re.search(r"\{0x1A[0-9A-Fa-f]+u,", line):
            continue
        include = re.match(r'(\s*#include\s+")([^"]+)(".*)', line)
        if include:
            target = (origin / include.group(2)).resolve().as_posix()
            line = f"{include.group(1)}{target}{include.group(3)}"
            if not line.endswith("\n"):
                line += "\n"
        if re.match(r"\s*\{0x[0-9A-Fa-f]+u,", line):
            entries += 1
        kept.append(line)
    body = "".join(kept)
    body, count = re.subn(r"const uint32_t recomp_dispatch_count = \d+;",
                          f"const uint32_t recomp_dispatch_count = {entries};", body, count=1)
    if count != 1:
        raise SystemExit("recomp_dispatch_count was not rewritten during measurement")
    return body.encode("utf-8")


def measure_modules(jobs: int, only: list[str] | None) -> tuple[list[dict], dict]:
    import build_android as ba
    editions = {}
    for release, label in ((None, "2009"), ("tension", "2008")):
        ba.configure_edition(release)
        profile = ROOT / "build/pgo" / f"{'void' if release is None else release}.profdata"
        flags = list(ba.GENERATED_FLAGS_BASE) + ["-DRECOMP_LOCAL_REGS", "-DRECOMP_PLAIN_MEMORY"]
        profile_rel = None
        if profile.is_file():
            profile_rel = profile.resolve().relative_to(ROOT).as_posix()
            flags += ["-fprofile-instr-use=" + profile_rel,
                      "-DVOID_PGO_PROFILE_" + ba.sha_file(profile)[:16]]
        modules = [m for m in ba.available_modules() if only is None or m in only]
        editions[label] = {"release": release, "flags": flags, "pgo": profile_rel,
                           "pgo_sha256": ba.sha_file(profile) if profile.is_file() else None,
                           "modules": modules, "overrides": sorted(ba.NATIVE_OVERRIDES)}
        print(f"[measure] {label}: {len(modules)} modules, pgo={editions[label]['pgo'] is not None}", flush=True)

    per_edition = {label: {} for label in editions}
    for label, info in editions.items():
        ba.configure_edition(info["release"])
        started = time.time()
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker, initargs=(info["release"],)) as pool:
            for module in info["modules"]:
                report = json.loads((ba.module_dir(module) / "report.json").read_text(encoding="utf-8"))
                names = list(report["sources"])
                futures = [pool.submit(_transform_one, (module, name)) for name in names]
                files = []
                errors = []
                for future in as_completed(futures):
                    row = future.result()
                    if "error" in row:
                        errors.append(row)
                    else:
                        files.append(row)
                files.sort(key=lambda row: row["name"])
                per_edition[label][module] = {
                    "files": files,
                    "errors": errors,
                    "headers": _headers(ba.module_dir(module)),
                    "source_bytes": sum(row["bytes"] for row in files),
                }
                print(f"[measure] {label} {module}: {len(files)} files, {len(errors)} errors, "
                      f"{per_edition[label][module]['source_bytes'] / 1e6:.1f} MB in {time.time() - started:.0f}s",
                      flush=True)
        dispatch = _dispatch_bytes(ba)
        per_edition[label]["recomp_dispatch.c"] = None if dispatch is None else {
            "sha256": _sha(dispatch), "bytes": len(dispatch)}
        manifest = {
            "edition": label,
            "flags": info["flags"],
            "pgo": info["pgo"],
            "pgo_sha256": info["pgo_sha256"],
            "overrides_sha256": _sha("\n".join(info["overrides"]).encode()),
            "modules": {},
            "dispatch": per_edition[label]["recomp_dispatch.c"],
        }
        for module, row in per_edition[label].items():
            if module == "recomp_dispatch.c":
                continue
            manifest["modules"][module] = {
                "headers": {item["name"]: item["sha256"] for item in row["headers"]},
                "files": {item["name"]: item["sha256"] for item in row["files"]},
            }
        manifest_path = REPORT_DIR / f"manifest-{label}.json"
        manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"[measure] wrote {manifest_path}", flush=True)

    modules = sorted(set(editions["2009"]["modules"]) | set(editions["2008"]["modules"]))
    rows = []
    for module in modules:
        left = per_edition["2009"].get(module)
        right = per_edition["2008"].get(module)
        row = {"module": module, "joined": False, "first_difference": None,
               "source_bytes": {"2009": None if left is None else left["source_bytes"],
                                "2008": None if right is None else right["source_bytes"]},
               "object_bytes": None,
               "identical_transformed_files": 0,
               "identical_transformed_bytes": 0}
        if left is None or right is None:
            row["first_difference"] = {"kind": "missing_module",
                                       "detail": "2009" if left is None else "2008"}
            rows.append(row)
            continue
        if left["errors"] or right["errors"]:
            row["first_difference"] = {"kind": "transform_error",
                                       "detail": (left["errors"] + right["errors"])[:4]}
            rows.append(row)
            continue
        left_headers = {item["name"]: item for item in left["headers"]}
        right_headers = {item["name"]: item for item in right["headers"]}
        header_names = sorted(set(left_headers) | set(right_headers))
        header_diff = None
        for name in header_names:
            a, b = left_headers.get(name), right_headers.get(name)
            if a is None or b is None or a["sha256"] != b["sha256"]:
                header_diff = name
                break
        left_files = {item["name"]: item for item in left["files"]}
        right_files = {item["name"]: item for item in right["files"]}
        file_names = sorted(set(left_files) | set(right_files))
        identical = []
        file_diff = None
        for name in file_names:
            a, b = left_files.get(name), right_files.get(name)
            if a is None or b is None or a["sha256"] != b["sha256"]:
                file_diff = name
                continue
            identical.append(a)
        row["identical_transformed_files"] = len(identical)
        row["identical_transformed_bytes"] = sum(item["bytes"] for item in identical)
        row["file_counts"] = {"2009": len(left_files), "2008": len(right_files)}
        row["header_counts"] = {"2009": len(left_headers), "2008": len(right_headers)}
        flags_differ = editions["2009"]["flags"] != editions["2008"]["flags"]
        if header_diff or file_diff or flags_differ:
            if file_diff and file_diff in left_files and file_diff in right_files:
                ba.configure_edition(None)
                left_text = _transform_file(ba, module, file_diff)
                ba.configure_edition("tension")
                right_text = _transform_file(ba, module, file_diff)
                detail = _first_difference(left_text, right_text)
            elif file_diff:
                detail = {"missing_from": "2008" if file_diff not in right_files else "2009"}
            else:
                detail = None
            kind = "header" if header_diff else "transformed_source" if file_diff else "flags"
            name = header_diff or file_diff
            row["first_difference"] = {"kind": kind, "name": name, "detail": detail,
                                       "flags_differ": flags_differ}
        else:
            row["joined"] = True
            row["first_difference"] = None
        rows.append(row)
    dispatch = {
        "2009": per_edition["2009"].get("recomp_dispatch.c"),
        "2008": per_edition["2008"].get("recomp_dispatch.c"),
    }
    same_dispatch = (dispatch["2009"] is not None and dispatch["2008"] is not None
                     and dispatch["2009"]["sha256"] == dispatch["2008"]["sha256"])
    return rows, {"editions": {label: {"flags": info["flags"], "pgo": info["pgo"],
                                      "pgo_sha256": info["pgo_sha256"]}
                               for label, info in editions.items()},
                  "dispatch_identical": same_dispatch, "dispatch_bytes": dispatch,
                  "excluded": [{"module": "d3dxcompiler",
                                "reason": "available_modules() does not compile it; Tension points shared_modules at the 2009 tree, so it is not a second copy"}]}


def _host_flags(release: str | None, ff_include: str | None) -> list[str]:
    import build_android as ba
    flags = list(ba.HOST_FLAGS) + ["-DVOID_ANDROID_APP"]
    if release:
        ba.configure_edition(release)
        flags += ["-DVOID_RELEASE", "-I" + ba.GENERATED.relative_to(ROOT).as_posix()]
    else:
        ba.configure_edition(None)
    return flags


def _preprocess(clang: Path, source: Path, flags: list[str]) -> bytes:
    result = subprocess.run([str(clang), "-E", "-P", *flags, str(source)], cwd=ROOT,
                            capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-2000:])
    return result.stdout


def _nm(tool: Path, path: Path) -> list[str]:
    result = subprocess.run([str(tool), "--defined-only", str(path)], cwd=ROOT,
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-2000:])
    names = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if parts:
            names.append(parts[-1])
    return names


def _sections(tool: Path, path: Path) -> list[str]:
    result = subprocess.run([str(tool), "--section-headers", str(path)], cwd=ROOT,
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-2000:])
    names = []
    for line in result.stdout.splitlines():
        text = line.strip()
        if text.startswith("Name:"):
            names.append(text.split(":", 1)[1].strip().split(" ", 1)[0])
    return names


def _host_one(source: Path, flags_2009: list[str], flags_2008: list[str], clang: Path,
              readobj: Path, nm: Path, out: Path, ff_include: str | None) -> dict:
    extra = ["-DRECOMP_PLAIN_MEMORY"] if source.name in PLAIN_MEMORY_HOST else []
    if source.name in FF_HOST:
        if not ff_include:
            return {"name": source.name, "accepted": False, "reason": "void_ff_spirv.inc is absent"}
        extra = extra + ["-I" + ff_include]
    left_flags = flags_2009 + extra
    right_flags = flags_2008 + extra
    try:
        left = _preprocess(clang, source, left_flags)
        right = _preprocess(clang, source, right_flags)
    except RuntimeError as error:
        return {"name": source.name, "accepted": False, "reason": "preprocess failed",
                "detail": str(error)[-500:]}
    if left != right:
        return {"name": source.name, "accepted": False, "reason": "preprocessed source differs",
                "source_bytes": source.stat().st_size, "detail": _first_difference(left, right)}
    objects = {}
    for label, flags in (("2009", left_flags), ("2008", right_flags)):
        obj = out / f"{source.stem}-{label}.o"
        result = subprocess.run([str(clang), *flags, "-c", str(source), "-o", str(obj)],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode:
            return {"name": source.name, "accepted": False, "reason": f"compile failed ({label})",
                    "detail": result.stderr[-1500:]}
        objects[label] = obj
    same = _sha(objects["2009"].read_bytes()) == _sha(objects["2008"].read_bytes())
    sections = _sections(readobj, objects["2009"])
    defined = _nm(nm, objects["2009"])
    shims = [name for name in sections if "void_shim" in name]
    if any(name.endswith("_shim") for name in defined):
        shims = shims or ["symbol:*_shim"]
    jni = sorted(name for name in defined if name.startswith("Java_") or name.startswith("JNI_"))
    runtime = sorted(set(defined) & RUNTIME_DEFINITIONS)
    reason = None
    if not same:
        reason = "object bytes differ under each edition's flags"
    elif shims:
        reason = "void_shims registration is collected by the engine link (__start_void_shims)"
    elif jni:
        reason = "JNI entry must be in the library System.load maps: " + ", ".join(jni[:4])
    elif runtime:
        reason = "defines engine runtime state: " + ", ".join(runtime)
    accepted = reason is None
    size = objects["2009"].stat().st_size
    return {"name": source.name, "accepted": accepted, "reason": reason, "object_bytes": size,
            "source_bytes": source.stat().st_size, "defined": len(defined), "shim_sections": shims,
            "object": str(objects["2009"]) if accepted else None}


def measure_host(jobs: int) -> dict:
    import build_android as ba
    from concurrent.futures import ThreadPoolExecutor
    ff = ROOT / "build/ff-spirv/void_ff_spirv.inc"
    ff_include = ff.parent.as_posix() if ff.is_file() else None
    readobj = ba.TOOLCHAIN / "bin/llvm-readobj.exe"
    nm = ba.TOOLCHAIN / "bin/llvm-nm.exe"
    out = REPORT_DIR / "host-obj"
    out.mkdir(parents=True, exist_ok=True)
    base_2009 = _host_flags(None, ff_include)
    base_2008 = _host_flags("tension", ff_include)
    sources = sorted((ROOT / "android/host").glob("*.c"))
    print(f"[measure] host files: {len(sources)}", flush=True)
    rows = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(_host_one, source, base_2009, base_2008, ba.CLANG, readobj, nm, out, ff_include)
                   for source in sources]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            size = row.get("object_bytes")
            reason = row.get("reason")
            print(f"[measure] host {row['name']}: {'keep' if row.get('accepted') else 'reject'}"
                  + (f" {size} bytes" if size else "")
                  + (f" ({reason})" if reason else ""), flush=True)
    rows.sort(key=lambda row: row["name"])
    accepted_bytes = []
    for row in rows:
        if row.get("accepted") and row.get("object"):
            accepted_bytes.append(Path(row["object"]).read_bytes())
            row.pop("object", None)
        else:
            row.pop("object", None)
    raw = sum(row.get("object_bytes") or 0 for row in rows if row.get("accepted"))
    packed = len(lzma.compress(b"".join(accepted_bytes), preset=6)) if accepted_bytes else 0
    for row in rows:
        path = ROOT / "android/host" / row["name"]
        if path.is_file():
            row["source_sha256"] = _sha(path.read_bytes())
    (REPORT_DIR / "host-manifest.json").write_text(json.dumps(
        {"files": {row["name"]: {"sha256": row.get("source_sha256"), "accepted": bool(row.get("accepted")),
                                 "object_bytes": row.get("object_bytes"), "reason": row.get("reason")}
                   for row in rows}}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"files": rows, "accepted": [row["name"] for row in rows if row.get("accepted")],
            "object_bytes": raw, "lzma_preset6_bytes": packed,
            "rejected_object_bytes": sum(row.get("object_bytes") or 0 for row in rows if not row.get("accepted"))}


def measure_function_probe(jobs: int) -> dict:
    """The same-named-body collage is not a candidate and is not built.

    common_lib no longer exposes that builder. jobs is accepted so the call
    shape stays the same as the module and host measurements.
    """
    del jobs
    return {
        "compared": 0,
        "raw_identical": 0,
        "shared_functions": 0,
        "body_bytes": 0,
        "object_bytes": 0,
        "dso_bytes": 0,
        "dso_lzma_preset6_bytes": 0,
        "built": False,
        "note": "No function-collage probe DSO is built. Whole-module identity is the only join rule, and this probe is not shipped.",
    }


def self_check() -> None:
    """The fast transform must match calling every edit unconditionally."""
    import build_android as ba

    def eager(source, text, local_xmm):
        for name in ba.NATIVE_OVERRIDES:
            text = text.replace(b"\nvoid %s(void) {" % name.encode(),
                                b"\nvoid %s_lifted(void) {" % name.encode(), 1)
        if source.name == "recomp_dispatch.c":
            return text
        module = source.parent.name[:-len("-x86")]
        if ba.RELEASE is None and b"FPU state is not a memory image here" in text:
            text = ba.patch_fpu_state(text, ba.module_image(module))
        if b"goto _ljump; }" in text:
            text = ba.direct_jump_tables(text, ba.module_image(module))
        if local_xmm:
            text = ba.localize_sse(text)
        text = ba.localize_fpu(text)
        text = ba.localize_physics_tree(text)
        text = ba.localize_physics_worker(text)
        hot = [b"sub_%08X" % target for name in ba.HOT_FUNCTIONS
               if (target := ba.compile_address(int(name[4:], 16)))]
        if hot:
            import re
            pattern = re.compile(rb"^void (?:" + b"|".join(hot) + rb")\(void\) \{", re.M)
            text = pattern.sub(rb'__attribute__((section(".text.hot"))) \g<0>', text)
        return text

    samples = [
        (None, ROOT / "generated/fs-x86/fs_0003.c"),
        (None, ROOT / "generated/fs-x86/fs_0006.c"),
        (None, ROOT / "generated/renderer-x86/renderer_0074.c"),
        (None, ROOT / "generated/renderer-x86/renderer_0052.c"),
        (None, ROOT / "generated/physxcore-x86/physxcore_0074.c"),
        ("tension", ROOT / "generated/tension/fs-x86/fs_0003.c"),
    ]
    for release, path in samples:
        if not path.is_file():
            print(f"[self-check] skip missing {path.name}", flush=True)
            continue
        ba.configure_edition(release)
        raw = path.read_bytes()
        left = eager(path, raw, True)
        right = ba.transform_generated_bytes(path, raw, True)
        if left != right:
            raise SystemExit(f"transform mismatch: {path}")
        print(f"[self-check] {path.parent.name}/{path.name} {len(raw)} bytes", flush=True)
    ba.configure_edition(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--modules", default="", help="Comma-separated module names; default is every shipped module")
    parser.add_argument("--skip-host", action="store_true")
    parser.add_argument("--skip-function-probe", action="store_true")
    parser.add_argument("--self-check-only", action="store_true")
    args = parser.parse_args()
    if args.jobs < 1 or args.jobs > 4:
        parser.error("--jobs must be 1..4")
    os.chdir(ROOT)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    self_check()
    if args.self_check_only:
        print("self-check passed")
        return
    only = [name for name in args.modules.split(",") if name] or None
    started = time.time()
    modules, meta = measure_modules(args.jobs, only)
    host = None if args.skip_host or only else measure_host(args.jobs)
    probe = None if args.skip_function_probe or only else measure_function_probe(args.jobs)
    joined = [row["module"] for row in modules if row["joined"]]
    host_bytes = 0 if host is None else host["object_bytes"]
    duplicate = host_bytes
    justified = bool(joined) or duplicate >= DUPLICATE_MINIMUM
    report = {
        "decision": "build" if justified else "omit",
        "duplicate_minimum_bytes": DUPLICATE_MINIMUM,
        "joined_modules": joined,
        "modules": modules,
        "host": host,
        "function_probe": probe,
        "expected_saving": {
            "uncompressed_duplicate_bytes": duplicate if not joined else None,
            "apk_lzma_preset6_bytes": None if host is None else host["lzma_preset6_bytes"],
            "process_pss_bytes": 0,
            "process_pss_reason": "One process loads one edition. Moving objects into a second DSO does not remove them from that process. PSS can rise by the dynamic loader, PLT and lost inlining.",
        },
        **meta,
        "seconds": round(time.time() - started, 1),
    }
    if justified:
        report["decision_reason"] = "A whole module joined or the accepted host objects reach the duplicate minimum."
    else:
        report["decision_reason"] = (
            "No lifted module is identical after the build's transforms, headers and flags. "
            "Accepted host objects are below the duplicate minimum. "
            "The same-named function DSO is not shipped."
        )
    path = REPORT_DIR / "report.json"
    path.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"[measure] decision={report['decision']} joined={joined or '-'} "
          f"host_objects={host_bytes} wrote {path}", flush=True)


if __name__ == "__main__":
    main()
