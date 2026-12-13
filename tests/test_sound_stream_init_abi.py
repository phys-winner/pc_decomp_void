"""Compare the native constructor to the original x86 lift on identical memory."""
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "android/host"


def function(source, signature):
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2]


def check(tmp, tension):
    stage = ROOT / "generated"
    if tension:
        stage /= "tension"
    module = stage / "sound-x86"
    # Original constructor, registration helper, vector insert, vector element copy.
    # Also exercise the channel-tail and exception inputs found in the boundary audit.
    ids = (("1405EFD0", "14061300", "1400B750", "1400BF20", "14061570", "14043306", "14044CCB")
           if tension else
           ("1405ED80", "140610B0", "1400BD70", "1400BD40", "14061320", "140432AB", "14044C5B"))
    bodies = {}
    for path in module.glob("sound_*.c"):
        source = path.read_text()
        for addr in ids:
            sig = f"void sub_{addr}(void) {{"
            if sig in source:
                bodies[addr] = function(source, sig)
    lifted = "\n".join(bodies[addr] for addr in ids)
    # Rename only the constructor, just as the real build does. All direct calls
    # inside the generated functions retain their original instructions.
    aliases = (("14064180", "1405D8C0", "14043B6D", "1405F440", "1400BFD0",
                "140101F0", "14044C40", "140487D9", "14048725") if tension else
               ("14063F30", "1405D670", "14043B62", "1405F1F0", "1400C020",
                "140101D0", "14044BD0", "140483F6", "14048342"))
    deps = set(re.findall(r"RECOMP_CALL\(sub_([A-F0-9]+)\)", lifted))
    stubs = "\n".join(f'void sub_{addr}(void) {{ unexpected(0x{addr}u); }}'
                      for addr in sorted(deps - set(ids) - set(aliases)))
    (tmp / "lifted.c").write_text(
        f'#define sub_{ids[0]} sub_{ids[0]}_lifted\n#define RECOMP_GENERATED_CODE\n'
        '#include "sound_funcs.h"\nvoid unexpected(uint32_t);\n' + lifted + "\n" + stubs)
    (tmp / "machine.h").write_text(
        '#include <stdint.h>\n#define __aarch64__ 1 /* select Android guest register model */\n'
        'extern unsigned char abi_guest[];\n#define VOID_GUEST_BASE ((uintptr_t)abi_guest)\n')
    (tmp / "call_guest.inc").write_text(function(
        (HOST / "threads.c").read_text(), "uint32_t void_call_guest(uint32_t"))
    defines = [f"-D{name}=sub_{addr}" for name, addr in zip(
        ("DIVIDE", "ARRAY_ALLOC", "VECTOR_CTOR", "ELEM_INIT", "VECTOR_ALLOC",
         "SEEK", "CRT_STRLEN", "CRT_MALLOC", "CRT_STRCPY_S"), aliases)]
    for negative in (False, True):
        source = (HOST / "sound_platform.c").read_text()
        if negative:
            line = "    g_edi = obj + 8u;\n"
            assert source.count(line) == 1
            source = source.replace(line, "")
        (tmp / "platform.c").write_text(source)
        exe = tmp / "ctor.exe"
        subprocess.run(["zig", "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1",
                        "-pthread", "-UNDEBUG",
                        "-I", HOST, "-Iandroid/runtime", "-I", module,
                        "-I", tmp, "-include", tmp / "machine.h", *defines,
                        f"-DORIGINAL=sub_{ids[0]}_lifted", f"-DPOST=sub_{ids[1]}",
                        f"-DTAIL=sub_{ids[4]}", f"-DEXCEPTION=sub_{ids[5]}", f"-DTHROW=sub_{ids[6]}",
                        *(["-DVOID_RELEASE", "-Igenerated/tension"] if tension else []),
                        *(["-DOLD_EDI"] if negative else []), "tests/sound_stream_init_abi_probe.c",
                        tmp / "lifted.c", HOST / "sound_pcm.c", "-o", exe], cwd=ROOT, check=True)
        subprocess.run([exe], check=True, timeout=15)
    print(f"PASS {'2008' if tension else '2009'} lifted/native stream fields, vector, ABI and old EDI control")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        for edition in (False, True):
            check(Path(work), edition)
