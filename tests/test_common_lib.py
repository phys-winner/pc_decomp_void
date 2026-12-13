"""Common-library decision: whole modules only, and no library when the saving is too small."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_android
import common_lib


def test_rejection_is_whole_module():
    files = {"a.c": "1", "b.c": "2"}
    headers = {"a.h": "h"}
    assert common_lib.rejection(files, files, headers, headers, True) is None
    assert "headers" in common_lib.rejection(files, files, headers, {"a.h": "other"}, True)
    assert "headers" in common_lib.rejection(files, files, headers, {}, True)
    assert "transformed sources" in common_lib.rejection(files, {"a.c": "1"}, headers, headers, True)
    assert "transformed sources" in common_lib.rejection(files, {"a.c": "1", "b.c": "no"}, headers, headers, True)
    assert "flags" in common_lib.rejection(files, files, headers, headers, False)
    # Identical function names are not a module. The predicate never sees them.
    assert common_lib.rejection({"only.c": "body"}, {"only.c": "body-differs"}, {}, {}, True)


def test_strip_keeps_functions():
    text = b"void sub_00000010(void) {\n    g_eax = 1;\n}\n"
    assert common_lib.strip_shared(text) == text


def test_link_refuses_library_and_translators():
    report = {"decision": "omit", "joined_modules": [], "modules": [{}, {}]}
    clean = ["clang", "-lvulkan", "-lGLESv3", "libvoid.so"]
    linked = common_lib.recheck_link(clean, "obj/host/d3d9_device.o\n", report)
    assert linked["library"] is None and linked["banned_clear"] and linked["decision"] == "omit"
    again = common_lib.recheck_link(clean, "obj/host/d3d9_device.o\n", report)
    assert linked == again
    for extra in (["libvoid_common.so"], ["obj/mojoshader/mojoshader.o"], ["obj/d3dxcompiler-x86/compiler.o"]):
        try:
            common_lib.recheck_link(clean + extra, "obj/host/d3d9_device.o\n", report)
        except SystemExit:
            continue
        raise AssertionError("link should have failed: " + " ".join(extra))
    try:
        common_lib.recheck_link(clean, "obj/host/d3d9_device.o\n", {"decision": "build", "joined_modules": []})
    except SystemExit:
        return
    raise AssertionError("a build decision must not take the omit link")


def test_measurement_report():
    report = common_lib.load_report()
    assert report["decision"] == "omit"
    assert report["joined_modules"] == []
    assert report["duplicate_minimum_bytes"] == 16 * 1024 * 1024
    modules = report["modules"]
    assert {row["module"] for row in modules} >= {
        "game", "gamemodule", "engine", "fs", "vfs", "sound", "video", "renderer",
        "nxcharacter", "physxcore", "physxcooking"}
    for row in modules:
        assert row["joined"] is False
        assert row["identical_transformed_files"] == 0
        assert row["first_difference"]["kind"] in {"header", "transformed_source", "flags", "missing_module"}
        assert row["object_bytes"] is None
    assert any(item["module"] == "d3dxcompiler" for item in report["excluded"])
    probe = report["function_probe"]
    assert probe["built"] is False
    assert probe["dso_bytes"] == 0
    assert probe["body_bytes"] < report["duplicate_minimum_bytes"]
    assert probe["shared_functions"] < 200
    host = report["host"]
    assert host["object_bytes"] < report["duplicate_minimum_bytes"]
    accepted = set(host["accepted"])
    for banned in ("android_main.c", "core.c", "d3d9_device.c", "files.c", "kernel32.c", "pe.c",
                   "msvcrt.c", "user32.c", "crt_native.c", "physx.c"):
        assert banned not in accepted, banned
    assert report["expected_saving"]["process_pss_bytes"] == 0
    assert report["editions"]["2009"]["pgo"] is None
    assert report["editions"]["2008"]["pgo"] == "build/pgo/tension.profdata"
    assert "Users" not in json.dumps(report)
    for edition in ("2009", "2008"):
        manifest = common_lib.load_manifest(edition)
        assert manifest["edition"] == edition
        assert manifest["modules"]
        assert manifest["dispatch"]["sha256"]


def test_current_sources_match_manifests():
    for edition in ("2009", "2008"):
        manifest = common_lib.recheck_edition(edition)
        assert manifest["edition"] == edition


def test_package_api_and_elf():
    scratch = Path(tempfile.mkdtemp(prefix="common-elf-", dir=ROOT / "build"))
    source = scratch / "anchor.c"
    source.write_text("void anchor(void) {}\n", encoding="utf-8")
    whole = scratch / "whole.so"
    command = [str(build_android.CLANG), "--target=" + build_android.TARGET, "-shared", "-fPIC",
               str(source), "-o", str(whole)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    info = common_lib.elf_dynamic(whole)
    assert common_lib.LIBRARY not in info["needed"]
    decision = common_lib.validate_package({"2009": whole}, monolithic=True, recheck=False)
    assert decision["library"] is None and decision["decision"] == "omit"
    probe = scratch / "libvoid_common.so"
    command = [str(build_android.CLANG), "--target=" + build_android.TARGET, "-shared", "-fPIC",
               "-Wl,-soname," + common_lib.LIBRARY, str(source), "-o", str(probe)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    needed = scratch / "needed.so"
    command = [str(build_android.CLANG), "--target=" + build_android.TARGET, "-shared", "-fPIC",
               "-Wl,-rpath,$ORIGIN", "-Wl,--no-as-needed", str(source), str(probe), "-o", str(needed)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    assert common_lib.LIBRARY in common_lib.elf_dynamic(needed)["needed"]
    try:
        common_lib.validate_package({"2009": needed, "2008": whole}, monolithic=True, recheck=False)
    except ValueError as error:
        assert "DT_NEEDED" in str(error)
    else:
        raise AssertionError("an engine that needs libvoid_common.so must be rejected")
    # The probe itself is not a shippable library: its soname is the common name.
    assert common_lib.elf_dynamic(probe)["soname"] == common_lib.LIBRARY


def test_link_inputs_add_nothing():
    assert common_lib.link_inputs() == []


def main():
    test_rejection_is_whole_module()
    test_strip_keeps_functions()
    test_link_refuses_library_and_translators()
    test_measurement_report()
    test_current_sources_match_manifests()
    test_package_api_and_elf()
    test_link_inputs_add_nothing()
    print("PASS: common library decision")


if __name__ == "__main__":
    main()
