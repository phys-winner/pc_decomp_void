"""Native Sound.dll platform: real entry points, callsite census, API 26 compile.

com_objects == 0 is not the proof. The proof is that the manager, stream, load,
play and commit entries leave sound_ds_create_attempts at 0, the PCM mix is
nonzero, and the original DirectSound bodies are on the override list.
Nonzero samples are not hearing proof: the device stream is muted.
"""
from pathlib import Path
import json
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG, HOST_FLAGS
from build_x86_incremental import compiler_environment

# 2009 guest, Tension guest, host macro. Cookie dtors are pinned by
# tools/lift_release.py and must appear in the regenerated Tension metadata.
PAIRS = (
    ("sub_14060CE0", "sub_14060F30", "SOUND_MANAGER_INIT", False),
    ("sub_14060460", "sub_140606B0", "SOUND_MANAGER_DTOR", True),
    ("sub_1405ED80", "sub_1405EFD0", "SOUND_STREAM_INIT", False),
    ("sub_1405E9C0", "sub_1405EC10", "SOUND_STREAM_DTOR", True),
    ("sub_14061FE0", "sub_14062230", "SOUND_LOAD_3D", False),
    ("sub_14062430", "sub_14062680", "SOUND_LOAD_2D", False),
    ("sub_14060140", "sub_14060390", "SOUND_FX_CLONE", False),
    ("sub_14061790", "sub_140619E0", "SOUND_INST_3D", False),
    ("sub_14062840", "sub_14062A90", "SOUND_INST_2D", False),
    ("sub_14061710", "sub_14061960", "SOUND_INST_3D_DTOR", True),
    ("sub_140627E0", "sub_14062A30", "SOUND_INST_2D_DTOR", True),
    ("sub_1400A120", "sub_1400A2C0", "SOUND_SOURCE_DTOR", True),
    ("sub_14006A30", "sub_14006A50", "SOUND_SOURCE_2D_DTOR", True),
    ("sub_1405E870", "sub_1405EAC0", "SOUND_STREAM_CURSOR", False),
    ("sub_1405EB60", "sub_1405EDB0", "SOUND_STREAM_PLAY", False),
    ("sub_1405E540", "sub_1405E790", "SOUND_CHANNEL_FREQUENCY", False),
    ("sub_1405E5B0", "sub_1405E800", "SOUND_CHANNEL_VOLUME", False),
    ("sub_14009FC0", "sub_1400A0E0", "SOUND_VOICE_VOLUME", False),
    ("sub_1400A6F0", "sub_1400A6E0", "SOUND_VOICE_PLAY", False),
    ("sub_1400A370", "sub_14009EA0", "SOUND_VOICE_HOLD", False),
    ("sub_1400A3F0", "sub_1400A460", "SOUND_VOICE_SEEK", False),
    ("sub_1400A600", "sub_1400A660", "SOUND_VOICE_FREQUENCY", False),
    ("sub_1400A1A0", "sub_140074A0", "SOUND_VOICE_DURATION", False),
    ("sub_14009E00", "sub_14009F20", "SOUND_VOICE_STATUS", False),
    ("sub_1405FFE0", "sub_14060230", "SOUND_LISTENER_SET", False),
    ("sub_140600C0", "sub_14060310", "SOUND_LISTENER_GET", False),
    ("sub_14061650", "sub_140618A0", "SOUND_3D_GET_DISTANCE", False),
    ("sub_140616A0", "sub_140618F0", "SOUND_3D_SET_POSITION", False),
    ("sub_140616D0", "sub_14061920", "SOUND_3D_GET_POSITION", False),
    ("sub_1405F560", "sub_1405F7B0", "SOUND_CHANNEL_REFILL", False),
    ("sub_1405F790", "sub_1405F9E0", "SOUND_CHANNEL_RUN", False),
    ("sub_1405DA50", "sub_1405DCA0", "SOUND_NOTIFY_REGISTER", False),
    ("sub_1405D900", "sub_1405DB50", "SOUND_NOTIFY_POLL", False),
    ("sub_1405E740", "sub_1405E990", "SOUND_OUTPUT_COMMIT", False),
    ("sub_14060070", "sub_140602C0", "SOUND_RATE_SUFFIX", False),
)

# Still lifted. A normal frame calls these; they must not move onto the override list.
KEPT = (
    "sub_1405E680",  # engine mixer
    "sub_140614B0",  # file open
    "sub_140612C0",  # file close
    "sub_14061440",  # decode
    "sub_1405E030",  # streaming thread
    "sub_1405E3D0",  # thread ctor
    "sub_1405F040",  # stream pump
    "sub_14060680",  # 3D load wrapper
    "sub_140609B0",  # 2D load wrapper
    "sub_14061D00",  # manager factory
)

PASSES = (
    "PASS rate-flag",
    "PASS haptics: silence, exhaustion, restart, stop, other events, forced event",
    "PASS distance",
    "PASS listener",
    "PASS stream-mix",
    "PASS cursor-pause",
    "PASS notify",
    "PASS missing",
    "PASS channel-fx",
    "PASS lifetime",
    "PASS directsound-absent",
    "PASS native-audible",
    "PASS seek-frequency",
)


def owner_of(text, needle):
    at = text.find(needle)
    assert at >= 0, needle
    head = text.rfind("\nvoid sub_", 0, at)
    assert head >= 0, needle
    line = text[head + 1:text.find("(", head)]
    assert line.startswith("void sub_")
    return line.split()[-1]


def census():
    overrides = (ROOT / "tools/build_android.py").read_text(encoding="utf-8")
    twins = (ROOT / "tools/lift_release.py").read_text(encoding="utf-8")
    platform = (ROOT / "android/host/sound_platform.c").read_text(encoding="utf-8")
    header = (ROOT / "android/host/sound_platform.h").read_text(encoding="utf-8")
    native = (ROOT / "android/host/sound_native.c").read_text(encoding="utf-8")
    dsound = (ROOT / "android/host/dsound.c").read_text(encoding="utf-8")
    audio = (ROOT / "android/host/void_audio.c").read_text(encoding="utf-8")
    funcs_2009 = (ROOT / "generated/sound-x86/sound_funcs.h").read_text(encoding="utf-8")
    funcs_2008 = (ROOT / "generated/tension/sound-x86/sound_funcs.h").read_text(encoding="utf-8")
    inline_2009 = (ROOT / "generated/sound-x86/sound_0013.c").read_text(encoding="utf-8")
    inline_2008 = (ROOT / "generated/tension/sound-x86/sound_0023.c").read_text(encoding="utf-8")
    release = json.loads((ROOT / "generated/tension/release.json").read_text(encoding="utf-8"))
    release_header = (ROOT / "generated/tension/release_overrides.h").read_text(encoding="utf-8")
    native_overrides = release["native_overrides"]
    assert "sub_140602C0" not in native_overrides
    assert "SOUND_RATE_SUFFIX" not in release_header
    platform_c = platform
    start = platform_c.index("static void commit_span")
    commit = platform_c[start:platform_c.index("\nstatic void ", start + 10)]
    assert "sound_pcm_voice_write(" in commit and "sound_pcm_voice_clear(" in commit
    assert "memcpy" not in commit and "memset" not in commit and "->pcm" not in commit
    for old, new, macro, _cookie in PAIRS:
        assert f'"{old}"' in overrides, old
        if macro == "SOUND_RATE_SUFFIX":
            # A reloc-masked match at an uncatalogued Tension RVA aborts finish.
            assert f'"{macro}"' not in twins, macro
            assert new in native, new
            assert f"void {macro}(void)" in native
            assert f"void {old}(void);" in funcs_2009
            assert f"void {new}(void);" not in funcs_2008
            assert "lea eax, [ecx*4 + 0x140cba44]" in inline_2009
            assert "lea eax, [ecx*4 + 0x140cba54]" in inline_2008
            at = inline_2009.find("0x1406151D")
            head = inline_2009.rfind("\nvoid sub_", 0, at)
            assert "void sub_140614B0(void)" in inline_2009[head:head + 40]
            at = inline_2008.find("0x1406176D")
            head = inline_2008.rfind("\nvoid sub_", 0, at)
            assert "void sub_14061700(void)" in inline_2008[head:head + 40]
            continue
        assert f'"{macro}"' in twins, macro
        assert new in header, new
        assert new in native_overrides, new
        assert f"#define {macro} {new}\n" in release_header, macro
        assert f"#define {macro}_LIFTED {new}_lifted\n" in release_header, macro
        assert f"void {macro}(void)" in platform, macro
        assert f"void {old}(void);" in funcs_2009, old
        assert f"void {new}(void);" in funcs_2008, new
    for name in KEPT:
        assert f'"{name}"' not in overrides, name
    assert "COM_METHOD" not in dsound
    assert "pcm_publish" not in dsound
    assert "CreateSoundBuffer" not in dsound
    assert "start_mixer" not in dsound
    assert "void_ds_callback_mix" not in dsound
    assert "sound_directsound_create8_guard" in dsound
    assert "DirectSoundCreate8" in dsound
    assert "void_ds_callback_mix" not in audio
    assert "void_sound_direct_render" not in audio
    assert "void_sound_pcm_render" in audio and "void_audio_fill" in audio
    assert "void SOUND_OUTPUT_COMMIT" not in native
    assert "DirectSoundCreate8" not in native
    assert "COM_METHOD" not in platform
    assert "pcm_publish" not in platform
    call_2009 = (ROOT / "generated/sound-x86/sound_0013.c").read_text(encoding="utf-8")
    call_2008 = (ROOT / "generated/tension/sound-x86/sound_0023.c").read_text(encoding="utf-8")
    assert call_2009.count("RECOMP_CALL(sub_1401EE1A)") == 1
    assert call_2008.count("RECOMP_CALL(sub_1401EE1A)") == 1
    assert owner_of(call_2009, "RECOMP_CALL(sub_1401EE1A)") == "sub_14060CE0"
    assert owner_of(call_2008, "RECOMP_CALL(sub_1401EE1A)") == "sub_14060F30"
    thunk_2009 = (ROOT / "generated/sound-x86/sound_0006.c").read_text(encoding="utf-8")
    thunk_2008 = (ROOT / "generated/tension/sound-x86/sound_0008.c").read_text(encoding="utf-8")
    assert "void sub_1401EE1A(void)" in thunk_2009
    assert "void sub_1401EE1A(void)" in thunk_2008
    print("PASS census: overrides, twins, thunk callers, no DirectSound methods")


def run_probe(edition):
    out = ROOT / "build/sound-platform-test" / edition
    out.mkdir(parents=True, exist_ok=True)
    compiler, env, _ = compiler_environment()
    flags = ["/nologo", "/O2", "/std:c11", "/W3", "/I" + str(ROOT / "android/host")]
    if edition == "2008":
        flags.append("/DVOID_RELEASE")
    exe = out / "probe.exe"
    built = subprocess.run(
        [str(compiler), *flags, str(ROOT / "tests/sound_platform_probe.c"),
         str(ROOT / "android/host/sound_pcm.c"), "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(edition + "\n" + built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    (out / "run.log").write_text(text, encoding="utf-8")
    if ran.returncode:
        raise RuntimeError(text + f"\nexit {ran.returncode}")
    assert f"edition={edition}" in text
    for line in PASSES:
        assert line in text, line
    print(text, end="")
    return text


def clang_api26():
    probe = ROOT / "build/session-20261130/audio-probe"
    if probe.exists():
        shutil.rmtree(probe)
    probe.mkdir(parents=True)
    sources = [
        "android/host/sound_platform.c",
        "android/host/dsound.c",
        "android/host/void_audio.c",
        "android/host/sound_pcm.c",
        "android/host/sound_native.c",
    ]
    try:
        for edition, extra in (("2009", []), ("2008", ["-DVOID_RELEASE", "-Igenerated/tension"])):
            for source in sources:
                obj = probe / f"{edition}-{Path(source).stem}.o"
                show = ["-H"] if edition == "2008" and source in (
                    "android/host/sound_platform.c", "android/host/sound_native.c") else []
                cmd = [str(CLANG), *HOST_FLAGS, *extra, *show, "-c", source, "-o", str(obj)]
                built = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
                log = built.stdout + built.stderr
                (probe / f"{edition}-{Path(source).stem}.log").write_text(log, encoding="utf-8")
                if built.returncode:
                    raise RuntimeError(source + " " + edition + "\n" + log)
                if edition == "2008" and source in ("android/host/sound_platform.c", "android/host/sound_native.c"):
                    if "release_overrides.h" not in log:
                        raise RuntimeError(source + " did not include generated/tension/release_overrides.h\n" + log)
        print("PASS api26 clang -c both editions")
    except Exception:
        raise
    else:
        shutil.rmtree(probe)


def main():
    census()
    first = run_probe("2009")
    second = run_probe("2008")
    assert first.replace("edition=2009", "") == second.replace("edition=2008", "")
    clang_api26()
    print("PASS sound platform")


if __name__ == "__main__":
    main()
