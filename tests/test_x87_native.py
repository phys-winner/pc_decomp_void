"""Original x86 bytes of two x87 leaves, run on this PC's CPU, against their lifted C.

Settles what a popped x87 register holds: the CPU marks it empty and keeps its
payload, as android/runtime fp_pop does; a model that zeroes it is wrong.
"""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_android import CLANG, Image
from build_x86_incremental import compiler_environment
from test_local_fpu import function


def main():
    out = ROOT / 'build/x87-native-test'
    out.mkdir(parents=True, exist_ok=True)
    bodies = function(ROOT / 'generated/renderer-x86/renderer_0052.c', 'sub_160902D0') + '\n' \
        + function(ROOT / 'generated/physxcore-x86/physxcore_0067.c', 'sub_181802C0')
    # The append's growth and range-error paths are not entered by the cases.
    calls = sorted(set(re.findall(r'RECOMP_CALL\((sub_\w+)\)', bodies)))
    stubs = ''.join(f'static void {name}(void) {{ assert(0); }}\n' for name in calls)
    header = (ROOT / 'android/runtime/recomp_types.h').read_text(encoding='utf-8')
    header = header.replace('#if defined(_MSC_VER) || !defined(__aarch64__)', '#if 0', 1)
    header, count = re.subn(r'static inline uint64_t __rdtsc\(void\) \{.*?\n\}', '', header, flags=re.S)
    assert count == 1
    header, count = re.subn(r'^#define ADDR\(va\).+$', '#define ADDR(va) ((uintptr_t)(uint32_t)(va))', header, flags=re.M)
    assert count == 1
    (out / 'runtime-fixture.h').write_text(header, encoding='utf-8')
    source = out / 'probe.c'
    source.write_text((ROOT / 'tests/x87_native_probe.c').read_text(encoding='utf-8')
                      .replace('/* LIFTED */', stubs + bodies), encoding='utf-8')
    files, digests = [], {}
    for name in ('RendererD3D', 'PhysXCore'):
        image = Image(ROOT / f'generated/input/{name}.dll')
        digests[name] = image.sha256
        # One block per module: its sections are less than 64 KiB apart.
        first, last = image.sections[0][0], max(a + s for a, s, _, _ in image.sections)
        block = bytearray(last - first)
        for start, _, raw, size in image.sections:
            block[start - first:start - first + size] = image.data[raw:raw + size]
        path = out / f'{name}.bin'
        path.write_bytes(struct.pack('<II', first, len(block)) + block)
        files.append(str(path))
    _, env, _ = compiler_environment()
    exe = out / 'probe.exe'
    built = subprocess.run([str(CLANG), '--target=i686-pc-windows-msvc', '-fuse-ld=link', '-O2', '-std=c11', '-msse2',
                            '-fno-strict-aliasing', '-fwrapv', '-ffp-contract=off', '-DRECOMP_TRACE', '-Iandroid/runtime', '-w', str(source),
                            '-o', str(exe), '-Wl,/BASE:0x400000,/DYNAMICBASE:NO,/SAFESEH:NO'],
                           cwd=ROOT, env=env, capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    checked = subprocess.run([str(exe), *files], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert checked.returncode == 0, f'{checked.returncode:#x} ' + checked.stdout[-3000:] + checked.stderr
    print(checked.stdout.strip())
    (out / 'result.json').write_text(json.dumps(dict(status='PASS', output=checked.stdout.strip(), images=digests,
        original_pe_executed=True), indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
