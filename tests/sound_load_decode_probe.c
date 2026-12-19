/* Production SOUND_LOAD through the real Vorbis read.
 *
 * VA_DECODE (2009 sub_14061440, Tension sub_14061690) does esi = edx + 8 and
 * calls ov_read cdecl (buffer, bytes, bitstream*). The first instruction of
 * the lifted read is cmp [esi+0x58], 2. A file object whose edx is the
 * seekable flag (1) therefore reads guest 0x61. This probe runs that helper,
 * once with the old edx and once from SOUND_LOAD_2D / SOUND_LOAD_3D.
 */
#include "guest_abi.h"
#include <assert.h>
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef VOID_RELEASE
#include "release_overrides.h"
#else
#define SOUND_VORBIS_OPEN1 sub_1400F440
#define SOUND_VORBIS_OPEN1_LIFTED sub_1400F440_lifted
#define SOUND_VORBIS_OPEN2 sub_1400F540
#define SOUND_VORBIS_OPEN2_LIFTED sub_1400F540_lifted
#define SOUND_VORBIS_READ sub_14010500
#define SOUND_VORBIS_READ_LIFTED sub_14010500_lifted
#define SOUND_VORBIS_CLEAR sub_1400F590
#define SOUND_VORBIS_CLEAR_LIFTED sub_1400F590_lifted
#define SOUND_VORBIS_PCM_TOTAL sub_1400F6D0
#define SOUND_VORBIS_PCM_TOTAL_LIFTED sub_1400F6D0_lifted
#define SOUND_VORBIS_PCM_SEEK sub_140101D0
#define SOUND_VORBIS_PCM_SEEK_LIFTED sub_140101D0_lifted
#endif

#define SOUND_PLATFORM_TEST
#include "sound_platform.c"

int probe_expect_pcm(const unsigned char *data, int len, int *channels, int *rate,
                      unsigned *frames, short **pcm);

void SOUND_VORBIS_OPEN1(void);
void SOUND_VORBIS_OPEN2(void);
void SOUND_VORBIS_READ(void);
void SOUND_VORBIS_CLEAR(void);
void SOUND_VORBIS_PCM_TOTAL(void);
void SOUND_VORBIS_PCM_SEEK(void);

uint8_t sound_guest[SOUND_GUEST_BYTES];
uint32_t g_eax, g_ecx, g_edx, g_ebx, g_esi, g_edi, g_ebp, g_esp;

static uint32_t bump = 0x10000u;
enum { CB_READ = 0x7F000001u, CB_SEEK = 0x7F000002u, CB_CLOSE = 0x7F000003u, CB_TELL = 0x7F000004u };
enum { ESP_CALL = 0xE00000u, BIT_SLOT = 0xF000u };

static const uint8_t *ogg_bytes;
static size_t ogg_len, ogg_pos;
static int stereo_want;
static uint32_t opened_file, decode_edx, decode_seekable, decoded_bytes;
static uint8_t *decoded_copy;
static int lifted_reads;
static uint32_t fault_esi, fault_addr;
static jmp_buf fault_jmp;
static int in_fault_probe;
static jmp_buf trap_jmp;
static const char *trap_why;

typedef struct blk { uint32_t at, size; } blk;
static blk blks[2048];
static int nblks;

void void_log(const char *fmt, ...) { (void)fmt; }
void void_host_thread_init(void) {}
long sysconf(int name) { (void)name; return 1; }

uint32_t void_galloc(uint32_t size) { return sound_guest_alloc(size); }
void void_gfree(uint32_t va) { (void)va; }

int void_sound_event_for_size(uint32_t bytes) { (void)bytes; return -1; }
void void_sound_event_played(int event) { (void)event; }
int void_sound_event_forced(int event) { (void)event; return 0; }
void void_touch_harvest_begin(void) {}
void void_touch_harvest_stop(void) {}
int void_touch_harvest_blocked(void) { return 0; }

void sound_guest_check(void)
{
    for (int i = 0; i < nblks; i++) {
        uint32_t mark;
        memcpy(&mark, sound_guest + blks[i].at + blks[i].size, 4);
        if (mark != 0xC5C5C5C5u) {
            fprintf(stderr, "guest overrun past 0x%X size 0x%X\n", blks[i].at, blks[i].size);
            abort();
        }
    }
}

uint32_t sound_guest_alloc(uint32_t size)
{
    sound_guest_check();
    uint32_t n = size ? (size + 15u) & ~15u : 16u;
    if (bump + n + 16u > 0xC00000u || nblks >= 2048) return 0;
    uint32_t at = bump;
    memset(sound_guest + at, 0, n);
    uint32_t mark = 0xC5C5C5C5u;
    memcpy(sound_guest + at + n, &mark, 4);
    bump = at + n + 16u;
    blks[nblks].at = at;
    blks[nblks].size = n;
    nblks++;
    return at;
}

uint32_t plat_alloc(uint32_t size) { return sound_guest_alloc(size); }
void plat_free(uint32_t va) { (void)va; }
void plat_trap(const char *why)
{
    trap_why = why;
    longjmp(trap_jmp, 1);
}

static void place_call(uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3, int n)
{
    g_esp = ESP_CALL;
    if (n > 0) MEM32(g_esp + 4) = a0;
    if (n > 1) MEM32(g_esp + 8) = a1;
    if (n > 2) MEM32(g_esp + 12) = a2;
    if (n > 3) MEM32(g_esp + 16) = a3;
}

uint32_t void_call_guest(uint32_t va, int nargs, const uint32_t *args, int stdcall_pops)
{
    (void)stdcall_pops;
    if (va == CB_READ) {
        uint32_t ptr = nargs > 0 ? args[0] : 0;
        uint32_t sz = nargs > 1 ? args[1] : 0;
        uint32_t nm = nargs > 2 ? args[2] : 0;
        uint32_t want = sz * nm;
        uint32_t have = ogg_pos < ogg_len ? (uint32_t)(ogg_len - ogg_pos) : 0;
        uint32_t n = want < have ? want : have;
        if (n && ptr) memcpy(GPTR(ptr), ogg_bytes + ogg_pos, n);
        ogg_pos += n;
        return sz == 1 ? n : (sz ? n / sz : 0);
    }
    if (va == CB_SEEK) {
        uint32_t lo = nargs > 1 ? args[1] : 0;
        uint32_t whence = nargs > 3 ? args[3] : 0;
        if (whence == 0) ogg_pos = lo;
        else if (whence == 1) ogg_pos += lo;
        else ogg_pos = ogg_len;
        if (ogg_pos > ogg_len) ogg_pos = ogg_len;
        return 0;
    }
    if (va == CB_TELL) return (uint32_t)ogg_pos;
    if (va == CB_CLOSE) return 0;
    fprintf(stderr, "unexpected vorbis callback 0x%08X\n", va);
    abort();
}

static void lifted_unused(const char *name)
{
    fprintf(stderr, "lifted %s entered\n", name);
    abort();
}

void SOUND_VORBIS_OPEN1_LIFTED(void) { lifted_unused("open1"); }
void SOUND_VORBIS_OPEN2_LIFTED(void) { lifted_unused("open2"); }
void SOUND_VORBIS_CLEAR_LIFTED(void) { lifted_unused("clear"); }
void SOUND_VORBIS_PCM_TOTAL_LIFTED(void) { lifted_unused("pcm_total"); }
void SOUND_VORBIS_PCM_SEEK_LIFTED(void) { lifted_unused("pcm_seek"); }

void SOUND_VORBIS_READ_LIFTED(void)
{
    lifted_reads++;
    fault_esi = g_esi;
    fault_addr = g_esi + 0x58u;
    g_eax = 0;
    g_esp += 4;
    if (in_fault_probe && fault_addr < 0x1000u) longjmp(fault_jmp, 1);
}

/* 2009 sub_14061440 / Tension sub_14061690, up to the ov_read call. */
static uint32_t real_decode(uint32_t edx, uint32_t dest, uint32_t bytes, uint32_t argbyte)
{
    if (!bytes) return 1;
    uint32_t vf = edx + 8u;
    uint32_t left = bytes;
    uint32_t ptr = dest;
    while (left) {
        MEM32(BIT_SLOT) = 0;
        place_call(ptr, left, BIT_SLOT, 0, 3);
        g_esi = vf;
        SOUND_VORBIS_READ();
        uint32_t n = g_eax;
        if (!n) {
            if ((argbyte & 0xFFu) == 0u) return 0;
            place_call(vf, 0, 0, 0, 3);
            SOUND_VORBIS_PCM_SEEK();
            continue;
        }
        if (n > left) return 0;
        ptr += n;
        left -= n;
    }
    return 1;
}

static void open_file(uint32_t file)
{
    ogg_pos = 0;
    place_call(CB_READ, CB_SEEK, CB_CLOSE, CB_TELL, 4);
    g_eax = file + 8u;
    g_ecx = file;
    SOUND_VORBIS_OPEN1();
    if (g_eax != 0) {
        fprintf(stderr, "open1 eax 0x%08X\n", g_eax);
        abort();
    }
    place_call(0, 0, 0, 0, 0);
    g_eax = file + 8u;
    SOUND_VORBIS_OPEN2();
    if (g_eax != 0) {
        fprintf(stderr, "open2 eax 0x%08X\n", g_eax);
        abort();
    }
    opened_file = file;
}

static void close_file(uint32_t file)
{
    place_call(0, 0, 0, 0, 0);
    g_edi = file + 8u;
    SOUND_VORBIS_CLEAR();
}

uint32_t plat_call(uint32_t va, int nargs, const uint32_t *args, int stdcall_pops)
{
    (void)nargs;
    (void)stdcall_pops;
    if (va == VA_FILE_OPEN) {
        uint32_t file = args ? args[0] : 0;
        assert(file);
        open_file(file);
        return 0;
    }
    if (va == VA_PCM_TOTAL) {
        place_call(args ? args[0] : 0, args && nargs > 1 ? args[1] : 0, 0, 0, 2);
        SOUND_VORBIS_PCM_TOTAL();
        return g_eax;
    }
    if (va == VA_DECODE) {
        decode_edx = g_edx;
        decode_seekable = g_edx ? MEM32(g_edx + 0xC) : 0;
        uint32_t dest = g_ecx, bytes = g_eax;
        uint32_t arg = args ? args[0] : 0;
        uint32_t ok = real_decode(g_edx, dest, bytes, arg);
        if (ok && bytes) {
            free(decoded_copy);
            decoded_copy = malloc(bytes);
            assert(decoded_copy);
            memcpy(decoded_copy, GPTR(dest), bytes);
            decoded_bytes = bytes;
        }
        return ok;
    }
    if (va == VA_FILE_CLOSE) {
        uint32_t file = args ? args[0] : 0;
        if (file) close_file(file);
        return 0;
    }
    if (va == VA_HEAP_ALLOC) return plat_alloc(g_eax);
    if (va == VA_OPERATOR_NEW) return plat_alloc(args ? args[0] : 0);
    if (va == VA_HEAP_FREE || va == VA_THREAD_CTOR || va == VA_THREAD_DTOR || va == VA_POST_INST)
        return 0;
    if (va == VA_BASE_2D || va == VA_BASE_3D) {
        uint32_t instance = args ? args[0] : 0;
        uint32_t flags = args && nargs > 1 ? args[1] : 0;
        float one = 1.f;
        if (instance) {
            MEM32(instance + 0x10) = 0;
            MEM32(instance + 0x14) = (flags >> 2) & 1u;
            memcpy(GPTR(instance + 0x18), &one, 4);
            memcpy(GPTR(instance + 0x1C), &one, 4);
            MEM8(instance + 0x24) = (uint8_t)(flags & 1u);
            MEM32(instance + 0x30) = instance;
        }
        return instance;
    }
    fprintf(stderr, "unexpected guest call 0x%08X\n", va);
    abort();
}

static uint32_t fbits(float v)
{
    uint32_t u;
    memcpy(&u, &v, 4);
    return u;
}

static void begin(void)
{
    g_esp = ESP_CALL;
    g_eax = g_ecx = g_edx = g_ebx = g_esi = g_edi = g_ebp = 0;
}

static uint32_t make_manager(uint32_t rate)
{
    sound_pcm_bind_banks(1, 1);
    uint32_t self = plat_alloc(0x80);
    uint32_t owner = plat_alloc(0x20);
    assert(self && owner);
    MEM32(owner + 0xC) = rate == 44100u ? 1u : 0u;
    begin();
    MEM32(g_esp + 4) = self;
    MEM32(g_esp + 8) = owner;
    g_edx = owner + 0xC;
    g_ecx = 0;
    SOUND_MANAGER_INIT();
    assert(g_eax == self);
    assert(MEM32(self + 0xC) == (rate == 44100u ? 1u : 0u));
    return self;
}

static void expect_old_edx(uint32_t rate)
{
    uint32_t file = plat_alloc(0x2D8u);
    uint32_t dest = plat_alloc(64);
    assert(file && dest);
    open_file(file);
    assert(MEM32(file + 0xC) == 1u);
    int before = lifted_reads;
    in_fault_probe = 1;
    int jumped = setjmp(fault_jmp);
    if (!jumped) {
        real_decode(MEM32(file + 0xC), dest, 64, 0);
        fprintf(stderr, "old edx returned without the guest fault\n");
        abort();
    }
    in_fault_probe = 0;
    assert(fault_esi == 9u);
    assert(fault_addr == 0x61u);
    assert(lifted_reads == before + 1);
    close_file(file);
    (void)rate;
    printf("PASS old-edx guest 0x61 host 0x2000000061\n");
}

static void load_and_play(const char *path)
{
    int channels = 0, rate = 0;
    unsigned total = 0;
    short *expect = NULL;
    int err = probe_expect_pcm(ogg_bytes, (int)ogg_len, &channels, &rate, &total, &expect);
    if (err || !expect) {
        fprintf(stderr, "stb open %s err %d\n", path, err);
        abort();
    }
    assert(channels == (stereo_want ? 2 : 1));
    assert(rate == 22050 || rate == 44100);
    size_t pcm_bytes = (size_t)total * (size_t)channels * 2u;

    uint32_t manager = make_manager((uint32_t)rate);
    uint32_t self = plat_alloc(0x40);
    uint32_t desc = plat_alloc(0x20);
    uint32_t name = plat_alloc(32);
    assert(self && desc && name);
    memcpy(GPTR(name + 8), "probe", 6);
    MEM32(desc + 0xC) = name;
    int lifts = lifted_reads;
    decode_edx = 0;
    opened_file = 0;
    begin();
    MEM32(g_esp + 4) = self;
    MEM32(g_esp + 8) = manager;
    MEM32(g_esp + 12) = desc;
    if (setjmp(trap_jmp)) {
        fprintf(stderr, "load rejected: %s\n", trap_why ? trap_why : "");
        abort();
    }
    if (stereo_want) SOUND_LOAD_2D();
    else SOUND_LOAD_3D();
    assert(g_eax == self);
    assert(opened_file);
    assert(decode_edx == opened_file);
    assert(decode_seekable == 1u);
    assert(decode_edx != decode_seekable);
    assert(lifted_reads == lifts);
    assert(decoded_copy && decoded_bytes == pcm_bytes);
    assert(memcmp(decoded_copy, expect, pcm_bytes) == 0);
    printf("PASS decoded %u bytes match stb\n", decoded_bytes);
    printf("PASS edx-is-file-object\n");

    uint32_t inst = plat_alloc(0x80);
    uint32_t pos = plat_alloc(16);
    assert(inst && pos);
    begin();
    g_ecx = 1u; /* loop bit, so a short file stays in the mix */
    g_edx = self;
    MEM32(g_esp + 4) = inst;
    MEM32(g_esp + 8) = manager;
    if (stereo_want) {
        SOUND_INST_2D();
    } else {
        MEM32(g_esp + 12) = pos;
        MEM32(g_esp + 16) = fbits(1.f);
        MEM32(g_esp + 20) = fbits(1000.f);
        SOUND_INST_3D();
    }
    assert(g_eax == inst);
    assert(MEM32(inst + 0x10) == 0);

    int nonzero = 0;
    int16_t mix[480 * 2];
    for (int block = 0; block < 4 && nonzero < 32; block++) {
        memset(mix, 0, sizeof mix);
        assert(void_sound_pcm_render(mix, 480) == 1);
        for (int i = 0; i < 480 * 2; i++) if (mix[i]) nonzero++;
    }
    assert(nonzero > 0);
    printf("PASS voice plays %d samples\n", nonzero);

    /* Load already closed the file. ov_read misses the native stream and
     * enters the lifted reader at the real vf, not at guest 0x61. The
     * instance still mixes its cloned PCM. */
    int mid = lifted_reads;
    in_fault_probe = 0;
    place_call(opened_file + 8u, 0, 0, 0, 3);
    g_esi = opened_file + 8u;
    SOUND_VORBIS_READ();
    assert(lifted_reads == mid + 1);
    assert(fault_addr == opened_file + 8u + 0x58u);
    assert(fault_addr != 0x61u);
    memset(mix, 0, sizeof mix);
    assert(void_sound_pcm_render(mix, 64) == 1);

    begin();
    g_ecx = self;
    if (stereo_want) SOUND_SOURCE_2D_DTOR();
    else SOUND_SOURCE_DTOR();
    memset(mix, 0, sizeof mix);
    assert(void_sound_pcm_render(mix, 64) == 1);

    begin();
    g_ecx = inst;
    if (stereo_want) SOUND_INST_2D_DTOR();
    else SOUND_INST_3D_DTOR();
    memset(mix, 0x5A, sizeof mix);
    assert(void_sound_pcm_render(mix, 64) == 0);
    assert(sound_ds_create_attempts == 0);
    printf("PASS decoder closed voice lived\n");
    printf("PASS directsound-absent\n");
    free(expect);
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        fprintf(stderr, "usage: sound-load-decode <ogg> <stereo 0|1>\n");
        return 2;
    }
    stereo_want = atoi(argv[2]);
    FILE *f = fopen(argv[1], "rb");
    if (!f) {
        perror(argv[1]);
        return 2;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    uint8_t *buf = malloc((size_t)n);
    assert(buf && n > 0);
    assert(fread(buf, 1, (size_t)n, f) == (size_t)n);
    fclose(f);
    ogg_bytes = buf;
    ogg_len = (size_t)n;
#ifdef VOID_RELEASE
    printf("edition=2008\n");
#else
    printf("edition=2009\n");
#endif
    expect_old_edx(0);
    load_and_play(argv[1]);
    sound_guest_check();
    free(buf);
    free(decoded_copy);
    return 0;
}
