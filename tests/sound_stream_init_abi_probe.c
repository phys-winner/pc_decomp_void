#include <assert.h>
#include "platform.c"
#include "call_guest.inc"

/* Sparse BSS lets the lift use the crash registers and its real image VAs.
 * The low guest page is observable so the old write is checked without a host fault. */
unsigned char abi_guest[0x14100000];
uint32_t g_eax, g_ecx, g_edx, g_ebx, g_esi, g_edi, g_ebp, g_esp, g_fs_base;
uint32_t g_flag_k, g_flag_a, g_flag_b, g_flag_cf, g_cur_func, g_backedges;
uint32_t g_icall_trace[ICALL_TRACE_SIZE], g_icall_from[ICALL_TRACE_SIZE], g_icall_trace_idx;
void (*recomp_yield_hook)(void);
xmm_t g_xmm[8];

enum { OBJ = 0x1e4a300, MANAGER = 0x1e4a1d0, OWNER = 0x1e4a100,
       STACK = 0x2da69c, ARRAY = 0x52000, VECTOR = 0x53000, DEVICE = 0x54000,
       CS_IMPORT = 0x55000, BUFFER_IMPORT = 0x55100, LEGACY_BUFFER = 0x56000,
       CANARY = 0xbaadf00d };
static uint32_t count;
static int critical_sections, vectors, elements;
static int seeks;
static jmp_buf caught;
void ORIGINAL(void);
void POST(void);
void TAIL(void);
void EXCEPTION(void);
void THROW(void);
void unexpected(uint32_t va) { fprintf(stderr, "unexpected call %08x\n", va); abort(); }
void void_lift_trap(uint32_t va, const char *why) { fprintf(stderr, "%s\n", why); unexpected(va); }
void void_log(const char *fmt, ...) { (void)fmt; }
/* Imports referenced by other platform entries. The constructor never takes them. */
void void_audio_backend_ensure(void) { abort(); }
uint32_t void_galloc(uint32_t n) { (void)n; abort(); }
void void_gfree(uint32_t p) { (void)p; abort(); }
int void_sound_event_for_size(uint32_t n) { (void)n; abort(); }
int void_sound_event_forced(int n) { (void)n; abort(); }
void void_sound_event_played(int n) { (void)n; abort(); }
int void_touch_harvest_blocked(void) { abort(); }
void void_touch_harvest_begin(void) { abort(); }
void SOUND_MANAGER_DTOR_LIFTED(void) { abort(); }
void SOUND_STREAM_DTOR_LIFTED(void) { abort(); }
void SOUND_SOURCE_DTOR_LIFTED(void) { abort(); }
void SOUND_SOURCE_2D_DTOR_LIFTED(void) { abort(); }
void SOUND_INST_3D_DTOR_LIFTED(void) { abort(); }
void SOUND_INST_2D_DTOR_LIFTED(void) { abort(); }

void DIVIDE(void)
{
    assert(MEM32(g_esp + 12) == 1000 && !MEM32(g_esp + 16) && !MEM32(g_esp + 8));
    g_eax = MEM32(g_esp + 4) / 1000;
    g_edx = 0;
    g_esp += 20;
}
void ARRAY_ALLOC(void)
{
    assert(g_edi == count * 0x60 + 4);
    g_eax = ARRAY;
    g_esp += 4;
}
void VECTOR_ALLOC(void)
{
    assert(g_ecx == 1);
    g_eax = VECTOR;
    g_esp += 4;
}
void VECTOR_CTOR(void)
{
    assert(MEM32(g_esp + 4) == ARRAY + 4 && MEM32(g_esp + 8) == 0x60);
    assert(MEM32(g_esp + 12) == count && MEM32(ARRAY) == count);
    assert(MEM32(g_esp + 16) == VA_ELEM_CTOR && MEM32(g_esp + 20) == VA_ELEM_DTOR);
    ++vectors;
    g_esp += 24;
}
void ELEM_INIT(void)
{
    assert(g_eax == OBJ && g_esi == ARRAY + 4 + elements * 0x60u);
    ++elements;
    g_esp += 4;
}
static void init_cs(void)
{
    assert(MEM32(g_esp + 4) == OBJ + 0x44 && !MEM32(OBJ + 0xC));
    ++critical_sections;
    MEM32(OBJ + 0x44) = 0x1d1d1d1d;
    g_esp += 8;
}
static void original_buffer(void)
{
    assert(MEM32(g_esp + 4) == DEVICE && MEM32(g_esp + 12) == OBJ + 0x18);
    MEM32(OBJ + 0x18) = LEGACY_BUFFER;
    g_eax = 0;
    g_esp += 20;
}
enum { CHANNEL = 0x81000, FILE_OBJ = 0x82000, MESSAGE = 0x83000, RAISE = 0x84000 };
void SEEK(void)
{
    assert(MEM32(g_esp + 4) == FILE_OBJ + 8);
    assert(MEM32(g_esp + 8) == 29 && MEM32(g_esp + 12) == 0);
    ++seeks;
    g_esp += 4;
}
void CRT_STRLEN(void)
{
    g_eax = (uint32_t)strlen(GPTR(MEM32(g_esp + 4)));
    g_esp += 4;
}
void CRT_MALLOC(void)
{
    assert(MEM32(g_esp + 4) == sizeof("missing sound file"));
    g_eax = MESSAGE;
    g_esp += 4;
}
void CRT_STRCPY_S(void)
{
    uint32_t n = MEM32(g_esp + 8);
    assert(MEM32(g_esp + 4) == MESSAGE && n == sizeof("missing sound file"));
    memcpy(GPTR(MESSAGE), GPTR(MEM32(g_esp + 12)), n);
    g_eax = 0;
    g_esp += 4;
}
static void raise_exception(void)
{
    uint32_t record = MEM32(g_esp + 16);
    uint32_t exception = MEM32(record + 4);
    assert(MEM32(record + 8) == 0x140b81d8 && MEM32(exception + 4) == MESSAGE);
    assert(!strcmp(GPTR(MESSAGE), "missing sound file"));
    longjmp(caught, 1);
}
recomp_func_t void_resolve(uint32_t va)
{
    switch (va) {
    case CS_IMPORT: return init_cs;
    case BUFFER_IMPORT: return original_buffer;
    case VA_POST_INST: return POST;
    case VA_ARRAY_NEW: return ARRAY_ALLOC;
    case VA_EH_VECTOR: return VECTOR_CTOR;
    case VA_ELEM_INIT: return ELEM_INIT;
    case VA_CHAN_TAIL: return TAIL;
    case VA_EXCEPTION_CTOR: return EXCEPTION;
    case VA_THROW: return THROW;
    case RAISE: return raise_exception;
    default: unexpected(va); return NULL;
    }
}

static void setup(int spare_capacity)
{
    memset(GPTR(OBJ), 0x5a, 0x70);
    memset(GPTR(MANAGER), 0, 0x40);
    memset(GPTR(VECTOR), 0, 16);
    MEM32(MANAGER + 4) = OWNER;
    MEM32(OWNER + 0x10) = DEVICE;
    MEM32(DEVICE) = DEVICE + 0x20;
    MEM32(DEVICE + 0x2c) = BUFFER_IMPORT;
    if (spare_capacity) {
        MEM32(MANAGER + 0xc) = MEM32(MANAGER + 0x10) = VECTOR;
        MEM32(MANAGER + 0x14) = VECTOR + 4;
    }
    MEM32(IMPORT_INIT_CS) = CS_IMPORT;
    MEM32(0x140b1c74) = 0x3f800000;
    MEM32(0x140cd3fc) = 17;
    MEM32(0x140cd41c) = 83;
    MEM32(0x28) = CANARY;
    g_eax = g_ecx = 0x1e4a424;
    g_edx = 1;
    g_edi = 0x24;
    g_ebx = MANAGER;
    g_esi = 0;
    g_ebp = 0x2da7d4;
    g_fs_base = 0x7000;
    MEM32(g_fs_base) = 0xffffffff;
    g_esp = STACK;
    MEM32(g_esp) = RECOMP_RETADDR;
    MEM32(g_esp + 4) = OBJ;
    MEM32(g_esp + 8) = MANAGER;
    MEM32(g_esp + 12) = count;
    elements = vectors = critical_sections = 0;
}

static void check_return(void)
{
    assert(g_esp == STACK + 16 && g_eax == OBJ && g_edi == 0x24 && g_ebx == MANAGER);
    assert(!g_esi && g_ebp == 0x2da7d4 && MEM32(g_fs_base) == 0xffffffff);
    assert(critical_sections == 1 && vectors == 1 && elements == count);
    assert(MEM32(MANAGER + 0xc) == VECTOR && MEM32(MANAGER + 0x10) == VECTOR + 4);
}

static void check_tail_and_throw(void)
{
    uint32_t quarter = 1600u * 22050u / 1000u;
    MEM32(OBJ + 0x14) = OWNER;
    MEM32(OBJ + 0x1c) = 2;
    MEM32(OBJ + 0x30) = MEM32(OWNER + 0xc) = 0;
    MEM32(CHANNEL + 4) = OBJ;
    MEM32(CHANNEL + 0x50) = FILE_OBJ;
    MEM32(FILE_OBJ + 8 + 0x58) = 2;
    MEM32(FILE_OBJ + 8 + 0x50) = 30;
    g_eax = 0x24;
    g_esp = STACK;
    MEM32(STACK + 4) = CHANNEL;
    MEM32(STACK + 8) = 0;
    MEM32(STACK + 12) = 3 * quarter - 4; /* rewind one stereo frame */
    SOUND_CHANNEL_RUN();
    assert(seeks == 1 && g_esp == STACK + 16);
    MEM32(0x140680bc) = RAISE;
    if (!setjmp(caught)) {
        plat_reject("missing sound file");
        abort();
    }
}

int main(void)
{
    for (count = 0; count <= 2; count += 2) for (int spare = 0; spare <= 1; ++spare) {
        setup(spare);
        ORIGINAL();
        check_return();
        assert(MEM32(0x28) == CANARY && MEM32(OBJ + 0xc) == MANAGER && MEM32(VECTOR) == OBJ + 8);
        assert(MEM32(OBJ + 0x18) == LEGACY_BUFFER);
        MEM32(OBJ + 0x18) = 0; /* The sole intentionally removed field. */
        unsigned char expected[0x70], manager[0x40];
        memcpy(expected, GPTR(OBJ), sizeof expected);
        memcpy(manager, GPTR(MANAGER), sizeof manager);
        uint32_t serial09 = MEM32(0x140cd3fc), serial08 = MEM32(0x140cd41c);
        setup(spare);
        SOUND_STREAM_INIT();
        check_return();
#ifdef OLD_EDI
        assert(MEM32(0x28) == MANAGER && MEM32(VECTOR) == 0x24 && !MEM32(OBJ + 0xc));
#else
        assert(MEM32(0x28) == CANARY && MEM32(VECTOR) == OBJ + 8);
        assert(!memcmp(expected, GPTR(OBJ), sizeof expected));
        assert(!memcmp(manager, GPTR(MANAGER), sizeof manager));
        assert(MEM32(0x140cd3fc) == serial09 && MEM32(0x140cd41c) == serial08);
#endif
        close_key(OBJ);
    }
    check_tail_and_throw();
    return 0;
}
