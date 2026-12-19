"""PC x87 FPREM (D9 F8) / FPREM1 (D9 F5) against android/host/core.c void_fpu_remainder.

Compiles the helper out of that file with stubs. At least 2000 random pairs,
quotient ties, NaN/Inf/zero, and exponent gaps past 63. Receipts under
cross_instr_math/work/lfb/the_void/.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / 'android' / 'host' / 'core.c'
OUT = ROOT.parent / 'cross_instr_math' / 'work' / 'lfb' / 'the_void'

SRC = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
#include <stdlib.h>

int g_fp_top;
double g_st[8];
int64_t g_st_i64[8];
int void_fpu_cmp;
static int trapped;
void void_lift_trap(uint32_t address, const char *instruction) {
    (void)address; (void)instruction; trapped = 1;
}

/* --- helper extracted from android/host/core.c --- */
__HELPER__

static uint64_t bits_of(double x) { uint64_t u; memcpy(&u, &x, 8); return u; }
static double from_bits(uint64_t u) { double x; memcpy(&x, &u, 8); return x; }

static void host_op(double x, double y, int nearest, double *r, unsigned *st) {
    unsigned short status = 0;
    double result;
    if (nearest)
        __asm__ volatile("fninit; fldl %2; fldl %1; .byte 0xd9, 0xf5; fnstsw %0; fstpl %3; fstp %%st(0)"
            : "=m"(status), "+m"(x) : "m"(y), "m"(result)
            : "memory", "st", "st(1)", "st(2)", "st(3)", "st(4)", "st(5)", "st(6)", "st(7)");
    else
        __asm__ volatile("fninit; fldl %2; fldl %1; .byte 0xd9, 0xf8; fnstsw %0; fstpl %3; fstp %%st(0)"
            : "=m"(status), "+m"(x) : "m"(y), "m"(result)
            : "memory", "st", "st(1)", "st(2)", "st(3)", "st(4)", "st(5)", "st(6)", "st(7)");
    *r = result;
    *st = status & 0x4700u;
}

static uint64_t rng = 0x1234567890ABCDEFull;
static uint64_t nextu(void) { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return rng; }

static int same_nan(uint64_t a, uint64_t b) { return a == b; }

int main(void) {
    int n = 0, bad = 0, ties = 0, gaps = 0;
    double edges[] = {
        0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1.5, -1.5, 2.0, 3.0, 7.0, 8.0, 9.0,
        0.1, -0.1, ldexp(1.0, -1070), ldexp(1.0, 60), ldexp(1.0, 80), ldexp(1.5, 90),
        ldexp(12345.0, 100), INFINITY, -INFINITY
    };
    int ne = (int)(sizeof edges / sizeof edges[0]);
    uint64_t nans[] = {
        0x7ff8000000000000ull, 0xfff8000000000001ull, 0x7ff0000000000001ull,
        0xfff0000000000002ull, 0x7ff8000000000002ull
    };
    for (int pass = 0; pass < 3; ++pass) {
        int limit = pass == 0 ? ne * ne : pass == 1 ? 5 * ne : 2200;
        for (int i = 0; i < limit; ++i) {
            double x, y;
            if (pass == 0) { x = edges[i / ne]; y = edges[i % ne]; }
            else if (pass == 1) {
                x = (i % 2) ? from_bits(nans[i % 5]) : edges[i % ne];
                y = (i % 2) ? edges[(i / 2) % ne] : from_bits(nans[(i / 3) % 5]);
                if ((i % 7) == 0) { x = from_bits(nans[i % 5]); y = from_bits(nans[(i + 1) % 5]); }
            } else {
                x = from_bits(nextu());
                y = from_bits(nextu());
                if (!isfinite(x)) x = (double)((int)(nextu() % 2001) - 1000);
                if (!isfinite(y) || y == 0.0) y = (double)((int)(nextu() % 51) - 25);
                if (y == 0.0) y = 1.0;
                if ((i % 17) == 0) { x = (double)((int)(nextu() % 80) * 2 + 1) * 0.5; y = 1.0; ++ties; }
                else if ((i % 17) == 1) { x = (double)((int)(nextu() % 80) * 2) * 0.5; y = 1.0; ++ties; }
                else if ((i % 17) == 2) { x = ldexp((double)((nextu() % 1000) + 0.5), 40 + (int)(nextu() % 80)); y = 1.0; ++gaps; }
            }
            for (int nearest = 0; nearest < 2; ++nearest) {
                double hr, sr; unsigned hs;
                host_op(x, y, nearest, &hr, &hs);
                g_fp_top = 2; g_st[0] = x; g_st[1] = y; trapped = 0;
                void_fpu_remainder(0, nearest);
                uint64_t got = bits_of(g_st[0]);
                unsigned ss = (unsigned)void_fpu_cmp & 0x4700u;
                ++n;
                int c2h = (hs & 0x400u) != 0, c2s = (ss & 0x400u) != 0;
                int ok = !trapped && ((c2h && c2s) || (!c2h && !c2s && same_nan(bits_of(hr), got) && hs == ss));
                if (!ok) {
                    if (bad < 20)
                        printf("BAD near=%d x=%016llx y=%016llx host %016llx/%04x soft %016llx/%04x trap=%d\n",
                            nearest, (unsigned long long)bits_of(x), (unsigned long long)bits_of(y),
                            (unsigned long long)bits_of(hr), hs, (unsigned long long)got, ss, trapped);
                    ++bad;
                }
            }
        }
    }
    printf("PASS fprem cases=%d bad=%d ties=%d huge_gaps=%d\n", n, bad, ties, gaps);
    return bad ? 1 : 0;
}
'''


def extract_helper(text: str) -> str:
    start = text.find('void void_fpu_remainder(')
    if start < 0:
        raise SystemExit('helper not found')
    # function ends at the closing brace of the definition; next decl is at column 0
    end = text.find('\nint void_lift32_span(', start)
    if end < 0:
        end = text.find('\nvoid ', start + 10)
    if end < 0:
        end = len(text)
    body = text[start:end].rstrip() + '\n'
    if 'isnan(y) || isnan(x)' not in body:
        raise SystemExit('helper extract missed the NaN propagation')
    return body


def linux(p: Path) -> str:
    s = p.resolve().as_posix()
    if len(s) >= 3 and s[1] == ':':
        return '/mnt/' + s[0].lower() + s[2:]
    return s


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    helper = extract_helper(CORE.read_text(encoding='utf-8'))
    src = OUT / 'fprem_native.c'
    exe = OUT / 'fprem_native'
    src.write_text(SRC.replace('__HELPER__', helper), encoding='utf-8', newline='\n')
    log = OUT / 'test-fprem.log'
    compile_cmd = ['wsl', '-d', 'Ubuntu-22.04', '--', 'clang', '-O1', '-ffp-contract=off',
                   '-fno-trapping-math', '-lm', linux(src), '-o', linux(exe)]
    p = subprocess.run(compile_cmd, capture_output=True, text=True)
    text = p.stdout + p.stderr
    if p.returncode:
        log.write_text(text)
        (OUT / 'test-fprem.exit').write_text(str(p.returncode) + '\n')
        print(text)
        return p.returncode
    r = subprocess.run(['wsl', '-d', 'Ubuntu-22.04', '--', linux(exe)], capture_output=True, text=True)
    text += r.stdout + r.stderr
    log.write_text(text)
    (OUT / 'test-fprem.exit').write_text(str(r.returncode) + '\n')
    print(text)
    return r.returncode


if __name__ == '__main__':
    sys.exit(main())
