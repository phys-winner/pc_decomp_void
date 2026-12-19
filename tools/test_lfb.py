"""Native x87 versus the old and new fdivp/fdivrp C forms. PC only, no device."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / 'cross_instr_math' / 'work' / 'lfb' / 'the_void'
HEADER = ROOT / 'android' / 'runtime' / 'instruction_math.h'
SRC = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
uint16_t g_fpu_sw, g_fpu_tw, g_fpu_cw;
unsigned g_fpu_top_bias;
int g_fp_top;
int void_fpu_cmp;
uint32_t g_mxcsr;
double g_st[8];
int64_t g_st_i64[8];
static void fp_st80(uint8_t *p, double v) { (void)p; (void)v; }
static double fp_ld80(const uint8_t *p) { (void)p; return 0; }
void void_lift_trap(uint32_t address, const char *instruction) {
    (void)address; (void)instruction;
}
#include "instruction_math.h"
#define FPU_CMP(x, y) ((x) < (y) ? -1 : (x) > (y) ? 1 : (x) == (y) ? 0 : 2)
#define SSE_COMI(a, b) ((a) < (b) ? 0x01u : (a) > (b) ? 0x00u : (a) == (b) ? 0x40u : 0x45u)

static double from_bits(uint64_t u) { double x; memcpy(&x, &u, 8); return x; }
static uint64_t bits_of(double x) { uint64_t u; memcpy(&u, &x, 8); return u; }
static int is_nan_bits(uint64_t u) { return ((u >> 52) & 0x7ff) == 0x7ff && (u & 0xfffffffffffffULL); }

static uint64_t native_div(uint64_t db, uint64_t vb, int rev, uint16_t cw) {
    double d = from_bits(db), v = from_bits(vb), r;
    uint16_t c = cw;
    /* GAS accepts `fdivp %st(1)` but encodes a non-popping divide, so the
     * opcode is explicit: DE F9 is fdivp st(1), DE F1 is fdivrp st(1). */
    if (!rev)
        __asm__ volatile("fninit; fldcw %3; fldl %1; fldl %2; .byte 0xde, 0xf9; fstpl %0"
                         : "=m"(r) : "m"(d), "m"(v), "m"(c) : "st", "st(1)", "memory");
    else
        __asm__ volatile("fninit; fldcw %3; fldl %1; fldl %2; .byte 0xde, 0xf1; fstpl %0"
                         : "=m"(r) : "m"(d), "m"(v), "m"(c) : "st", "st(1)", "memory");
    return bits_of(r);
}
static uint64_t c_new(uint64_t db, uint64_t vb, int rev) {
    double D = from_bits(db), _v = from_bits(vb);
    double r = rev ? _v / D : D / _v;
    return bits_of(r);
}
static uint64_t c_old(uint64_t db, uint64_t vb, int rev) {
    double D = from_bits(db), _v = from_bits(vb);
    double r = rev ? (D == 0.0 ? _v : _v / D) : (_v == 0.0 ? D : D / _v);
    return bits_of(r);
}
static uint32_t native_fist(double x, int tp) {
    uint32_t r; uint16_t cw = 0x037f;
    if (!tp)
        __asm__ volatile("fninit; fldcw %1; fldl %2; fistpl %0" : "=m"(r) : "m"(cw), "m"(x) : "st", "memory");
    else
        __asm__ volatile("fninit; fldcw %1; fldl %2; fisttpl %0" : "=m"(r) : "m"(cw), "m"(x) : "st", "memory");
    return r;
}
static uint16_t native_sw(double a, double b, int kind) {
    uint16_t sw = 0;
    if (kind == 0)
        __asm__ volatile("fninit; fldl %1; fldl %2; fcompp; fnstsw %0" : "=m"(sw) : "m"(b), "m"(a) : "st", "memory");
    else if (kind == 1)
        __asm__ volatile("fninit; fldl %1; fldl %2; fucompp; fnstsw %0" : "=m"(sw) : "m"(b), "m"(a) : "st", "memory");
    else if (kind == 2) {
        unsigned long flags;
        __asm__ volatile("fninit; fldl %2; fldl %1; fcomip %%st(1), %%st; fstp %%st; pushfq; popq %0"
                         : "=r"(flags) : "m"(a), "m"(b) : "st", "memory");
        return (uint16_t)(flags & 0x45);
    } else if (kind == 3)
        __asm__ volatile("fninit; fldl %1; ftst; fnstsw %0; fstp %%st" : "=m"(sw) : "m"(a) : "st", "memory");
    else
        __asm__ volatile("fninit; fldl %1; fxam; fnstsw %0; fstp %%st" : "=m"(sw) : "m"(a) : "st", "memory");
    return sw;
}

int main(void) {
    static const uint64_t ops[] = {
        0x0000000000000000ULL, 0x8000000000000000ULL,
        0x0000000000000001ULL, 0x8000000000000001ULL,
        0x3ff0000000000000ULL, 0xbff0000000000000ULL,
        0x4008000000000000ULL, 0xc008000000000000ULL,
        0x7fefffffffffffffULL, 0xffefffffffffffffULL,
        0x7ff0000000000000ULL, 0xfff0000000000000ULL,
        0x7ff8000000000001ULL, 0x7ff0000000000001ULL
    };
    static const uint16_t cws[] = {0x007f, 0x027f, 0x037f}; /* PC24, PC53, PC64, RC nearest */
    int pc53_bad = 0, old_fail = 0, nan_diff = 0, pc_other = 0, n = 0;
    for (int ci = 0; ci < 3; ci++) for (int rev = 0; rev < 2; rev++)
    for (int i = 0; i < 14; i++) for (int j = 0; j < 14; j++) {
        uint64_t nat = native_div(ops[i], ops[j], rev, cws[ci]);
        uint64_t nw = c_new(ops[i], ops[j], rev);
        uint64_t old = c_old(ops[i], ops[j], rev);
        n++;
        int nan = is_nan_bits(nat) || is_nan_bits(nw);
        if (nan) { if (nat != nw) nan_diff++; continue; }
        if (nat != nw) {
            if (ci == 1) pc53_bad++;
            else pc_other++;
        }
        if (ci == 1 && !rev && ops[j] == 0 && ops[i] == 0x3ff0000000000000ULL) {
            if (old == nat) { fprintf(stderr, "old form matched x/0\\n"); return 3; }
            if (nw != nat) { fprintf(stderr, "new form missed x/0 %llx %llx\\n", (unsigned long long)nw, (unsigned long long)nat); return 4; }
            old_fail++;
        }
    }
    int fist_ok = 0;
    uint64_t specials[] = {0x7ff0000000000000ULL, 0xfff0000000000000ULL, 0x7ff8000000000001ULL, 0xfff8000000000000ULL};
    for (int tp = 0; tp < 2; tp++) for (int i = 0; i < 4; i++) {
        double x = from_bits(specials[i]);
        uint32_t got = (uint32_t)lift32_fist(x, 32, 0x037f, tp);
        uint32_t nat = native_fist(x, tp);
        if (got != 0x80000000u || nat != 0x80000000u) {
            fprintf(stderr, "fist tp=%d bits=%llx got=%08x nat=%08x\\n", tp, (unsigned long long)specials[i], got, nat);
            return 5;
        }
        fist_ok++;
    }
    double nan = from_bits(0x7ff8000000000001ULL);
    int cmp_ok = 0;
    if (FPU_CMP(nan, 1.0) != 2) return 6;
    if (SSE_COMI(nan, 1.0) != 0x45u) return 7;
    uint16_t sw = native_sw(nan, 1.0, 0);
    if ((sw & 0x4500) != 0x4500) { fprintf(stderr, "fcom sw %04x\\n", sw); return 8; }
    sw = native_sw(nan, 1.0, 1);
    if ((sw & 0x4500) != 0x4500) { fprintf(stderr, "fucom sw %04x\\n", sw); return 9; }
    if (native_sw(nan, 1.0, 2) != 0x45) return 10;
    sw = native_sw(nan, 0.0, 3);
    if ((sw & 0x4500) != 0x4500) { fprintf(stderr, "ftst sw %04x\\n", sw); return 11; }
    sw = native_sw(nan, 0.0, 4);
    if ((sw & 0x4500) != 0x0100 && (sw & 0x4700) != 0x0100) {
        /* C0 set, C2 and C3 clear: 0x0100, sign in C1. */
        if ((sw & 0x4500) != 0x0100) { fprintf(stderr, "fxam sw %04x\\n", sw); return 12; }
    }
    cmp_ok = 5;
    printf("PASS lfb div cases=%d pc53_finite_mismatch=%d pc24_or_pc64_finite_mismatch=%d nan_payload_diff=%d old_x0_rejected=%d fist=%d cmp=%d\\n",
           n, pc53_bad, pc_other, nan_diff, old_fail, fist_ok, cmp_ok);
    return pc53_bad ? 2 : 0;
}
'''


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    src = OUT / 'lfb_native.c'
    exe = OUT / 'lfb_native'
    src.write_text(SRC)
    compile_cmd = ['wsl', '-d', 'Ubuntu-22.04', '--', 'clang', '-O1', '-ffp-contract=off', '-fno-trapping-math',
                   '-I' + str(HEADER.parent).replace('\\', '/'), str(src).replace('\\', '/'), '-lm', '-o',
                   str(exe).replace('\\', '/')]
    # WSL paths: harness style /mnt/e/...
    def linux(p: Path) -> str:
        s = p.resolve().as_posix()
        if len(s) >= 3 and s[1] == ':':
            return '/mnt/' + s[0].lower() + s[2:]
        return s
    compile_cmd = ['wsl', '-d', 'Ubuntu-22.04', '--', 'clang', '-O1', '-ffp-contract=off', '-fno-trapping-math',
                   '-I' + linux(HEADER.parent), linux(src), '-lm', '-o', linux(exe)]
    log = OUT / 'test-lfb.log'
    p = subprocess.run(compile_cmd, capture_output=True, text=True)
    text = p.stdout + p.stderr
    if p.returncode:
        log.write_text(text)
        (OUT / 'test-lfb.exit').write_text(str(p.returncode) + '\n')
        print(text)
        return p.returncode
    r = subprocess.run(['wsl', '-d', 'Ubuntu-22.04', '--', linux(exe)], capture_output=True, text=True)
    text += r.stdout + r.stderr
    log.write_text(text)
    (OUT / 'test-lfb.exit').write_text(str(r.returncode) + '\n')
    print(text)
    return r.returncode


if __name__ == '__main__':
    sys.exit(main())
