/* Register file, dispatch, CPUID, x87 helpers and fatal diagnostics. */
#define _GNU_SOURCE
#include "host.h"
#include <errno.h>
#include <signal.h>
#include <stdatomic.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/mman.h>
#ifdef __ANDROID__
#include <android/log.h>
#endif

/* ------------------------------------------------------------ register file */
VOID_HIDDEN uint32_t g_eax, g_ecx, g_edx, g_esp, g_ebx, g_esi, g_edi, g_ebp;
VOID_HIDDEN double g_st[8];
VOID_HIDDEN int g_fp_top;
VOID_HIDDEN uint16_t g_fpu_cw = 0x027F;
uint16_t g_fpu_sw, g_fpu_tw = 0xffff;
unsigned g_fpu_top_bias;
VOID_HIDDEN uint16_t g_seg_cs, g_seg_ds, g_seg_es, g_seg_fs, g_seg_gs, g_seg_ss;
VOID_HIDDEN uint64_t g_mm[8];
VOID_HIDDEN xmm_t g_xmm[8];
VOID_HIDDEN uint32_t g_mxcsr = 0x1F80;
VOID_HIDDEN uint32_t g_fs_base, g_gs_base, g_es_base;
VOID_HIDDEN ptrdiff_t g_mem_base = (ptrdiff_t)VOID_GUEST_BASE;
VOID_HIDDEN uint32_t g_cur_func;
VOID_HIDDEN uint32_t g_icall_trace[ICALL_TRACE_SIZE], g_icall_from[ICALL_TRACE_SIZE];
VOID_HIDDEN uint32_t g_icall_trace_idx, g_icall_count;
VOID_HIDDEN uint32_t g_flag_k, g_flag_a, g_flag_b, g_flag_cf;
VOID_HIDDEN int void_fpu_cmp = 1;
VOID_HIDDEN int64_t g_st_i64[8];
VOID_HIDDEN void (*recomp_yield_hook)(void);
VOID_HIDDEN uint32_t g_backedges;
#define VOID_ENTER_RING 1024
VOID_HIDDEN uint32_t g_enter_trace[VOID_ENTER_RING];
VOID_HIDDEN uint32_t g_enter_idx;

int void_verbose;

void void_regs_save(void_regs *r)
{
    r->eax = g_eax; r->ecx = g_ecx; r->edx = g_edx; r->ebx = g_ebx;
    r->esp = g_esp; r->ebp = g_ebp; r->esi = g_esi; r->edi = g_edi;
    r->fs = g_fs_base; r->cur = g_cur_func;
    r->flag_k = g_flag_k; r->flag_a = g_flag_a; r->flag_b = g_flag_b; r->flag_cf = g_flag_cf;
    memcpy(r->st, g_st, sizeof g_st);
    memcpy(r->st_i64, g_st_i64, sizeof g_st_i64);
    r->fp_top = g_fp_top; r->fpu_cmp = void_fpu_cmp; r->fpu_cw = g_fpu_cw;
    r->fpu_sw=g_fpu_sw; r->fpu_tw=g_fpu_tw; r->fpu_top_bias=g_fpu_top_bias;
    memcpy(r->mm, g_mm, sizeof g_mm);
    memcpy(r->xmm, g_xmm, sizeof g_xmm);
    r->mxcsr = g_mxcsr;
    r->eh_frames = g_eh_frames; r->eh_obj = g_eh_obj; r->eh_info = g_eh_info;
}

void void_regs_load(const void_regs *r)
{
    g_eax = r->eax; g_ecx = r->ecx; g_edx = r->edx; g_ebx = r->ebx;
    g_esp = r->esp; g_ebp = r->ebp; g_esi = r->esi; g_edi = r->edi;
    g_fs_base = r->fs; g_cur_func = r->cur;
    g_flag_k = r->flag_k; g_flag_a = r->flag_a; g_flag_b = r->flag_b; g_flag_cf = r->flag_cf;
    memcpy(g_st, r->st, sizeof g_st);
    memcpy(g_st_i64, r->st_i64, sizeof g_st_i64);
    g_fp_top = r->fp_top; void_fpu_cmp = r->fpu_cmp; g_fpu_cw = r->fpu_cw;
    g_fpu_sw=r->fpu_sw; g_fpu_tw=r->fpu_tw; g_fpu_top_bias=r->fpu_top_bias;
    memcpy(g_mm, r->mm, sizeof g_mm);
    memcpy(g_xmm, r->xmm, sizeof g_xmm);
    g_mxcsr = r->mxcsr;
    g_eh_frames = (recomp_ehframe_t *)r->eh_frames; g_eh_obj = r->eh_obj; g_eh_info = r->eh_info;
}

/* --------------------------------------------------------------- logging */
/* Session log lives on shared storage. A FUSE write usually returns quickly and sometimes
 * stalls long enough to matter, and void_log runs on guest threads and on the AAudio callback
 * (android_main.c, the 10 s level line). Lines are copied into a bounded ring under log_lock;
 * one writer thread performs the file write. stderr and logcat still happen on the caller.
 * VOID_LOG_SYNC (unset, empty, or "0" means async) keeps the file write on the caller. */
#define LOG_RING_SIZE (1u << 20)
static pthread_mutex_t log_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t log_drain_lock = PTHREAD_MUTEX_INITIALIZER;
static FILE *log_file;
static char log_ring[LOG_RING_SIZE];
static _Atomic uint64_t log_ring_head; /* next byte to produce; mutated under log_lock */
static _Atomic uint64_t log_ring_tail; /* next byte to write; mutated under log_drain_lock */
static _Atomic int log_fd = -1;
static int log_sync;
static int log_writer_state; /* 0 not started, 1 running, -1 start failed or disabled */
static pthread_once_t log_mode_once = PTHREAD_ONCE_INIT;
static pthread_once_t log_writer_once = PTHREAD_ONCE_INIT;
_Static_assert(ATOMIC_INT_LOCK_FREE == 2, "session log fd must be lock-free for the signal path");
_Static_assert(ATOMIC_LLONG_LOCK_FREE == 2, "session log ring indices must be lock-free for the signal path");

static void log_at_exit(void)
{
    void_log_flush();
}

static void log_mode_init(void)
{
    const char *sync = getenv("VOID_LOG_SYNC");
    log_sync = sync && sync[0] && strcmp(sync, "0") != 0;
    atexit(log_at_exit);
}

/* Bytes actually written. EINTR is retried. Any other error stops so the caller can keep
 * the unwritten tail; a dead filesystem must not spin inside flush. */
static size_t log_write_some(int fd, const char *data, size_t length)
{
    size_t done = 0;
    while (done < length) {
        ssize_t n = write(fd, data + done, length - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (n == 0) break;
        done += (size_t)n;
    }
    return done;
}

/* log_drain_lock held. Advances the tail only past bytes write() accepted. */
static void log_drain_locked(void)
{
    uint64_t head = atomic_load_explicit(&log_ring_head, memory_order_acquire);
    uint64_t tail = atomic_load_explicit(&log_ring_tail, memory_order_relaxed);
    int fd = atomic_load_explicit(&log_fd, memory_order_acquire);
    while (tail < head) {
        size_t at = (size_t)(tail % LOG_RING_SIZE);
        size_t n = (size_t)(head - tail);
        if (n > LOG_RING_SIZE - at) n = LOG_RING_SIZE - at;
        if (fd < 0) break;
        size_t wrote = log_write_some(fd, log_ring + at, n);
        tail += wrote;
        if (wrote < n) break;
    }
    atomic_store_explicit(&log_ring_tail, tail, memory_order_release);
}

static void log_drain(void)
{
    pthread_mutex_lock(&log_drain_lock);
    log_drain_locked();
    pthread_mutex_unlock(&log_drain_lock);
}

static void *log_writer(void *unused)
{
    (void)unused;
    /* pthread_create inherits the guest thread's narrowed mask. This is the
     * restore threads.c already provides; there is no separate affinity symbol. */
    void_host_thread_init();
    for (;;) {
        struct timespec delay = { 0, 20000000 };
        nanosleep(&delay, NULL);
        if (atomic_load_explicit(&log_ring_tail, memory_order_acquire)
            != atomic_load_explicit(&log_ring_head, memory_order_acquire))
            log_drain();
    }
    return NULL;
}

static void log_writer_start(void)
{
    const char *fail = getenv("VOID_LOG_WRITER_FAIL");
    pthread_t thread;
    if (fail && fail[0] && strcmp(fail, "0") != 0) {
        log_writer_state = -1;
        return;
    }
    log_writer_state = 1;
    if (pthread_create(&thread, NULL, log_writer, NULL) != 0) {
        log_writer_state = -1;
        return;
    }
    pthread_detach(thread);
}

/* Host signal: replay bytes already queued. No mutex. The tail stays where the
 * writer left it; storing it here can move it backwards across bytes the producer
 * has reused. A line may therefore be written twice. */
static void log_drain_from_signal(int fd)
{
    uint64_t head = atomic_load_explicit(&log_ring_head, memory_order_acquire);
    uint64_t tail = atomic_load_explicit(&log_ring_tail, memory_order_acquire);
    if (fd < 0 || head < tail || head - tail > LOG_RING_SIZE) return;
    while (tail < head) {
        size_t at = (size_t)(tail % LOG_RING_SIZE);
        size_t n = (size_t)(head - tail);
        if (n > LOG_RING_SIZE - at) n = LOG_RING_SIZE - at;
        size_t wrote = log_write_some(fd, log_ring + at, n);
        tail += wrote;
        if (wrote < n) return;
    }
}

static uint64_t log_ring_used(void)
{
    uint64_t head = atomic_load_explicit(&log_ring_head, memory_order_relaxed);
    uint64_t tail = atomic_load_explicit(&log_ring_tail, memory_order_acquire);
    return head >= tail ? head - tail : 0;
}

/* log_lock held. Copies one line and its newline. Sync mode, a failed writer and an
 * oversized line write on this caller after any queued bytes. A full ring is drained
 * here (the writer never takes log_lock). If the file accepts nothing, the line stays
 * on stderr and is not written ahead of bytes still in the ring. */
static void log_file_line(const char *line, size_t length)
{
    int fd = atomic_load_explicit(&log_fd, memory_order_acquire);
    size_t need = length + 1;
    int direct;
    if (fd < 0) return;
    if (!log_sync && need <= LOG_RING_SIZE) pthread_once(&log_writer_once, log_writer_start);
    direct = log_sync || log_writer_state < 0 || need > LOG_RING_SIZE;
    if (!direct && log_ring_used() + need > LOG_RING_SIZE) {
        log_drain();
        if (log_ring_used() + need > LOG_RING_SIZE) {
            fprintf(stderr, "[void] session log write stalled; %zu bytes stay on stderr only\n", need);
            return;
        }
    }
    if (direct) {
        log_drain();
        if (log_ring_used() != 0) {
            fprintf(stderr, "[void] session log write stalled; %zu bytes stay on stderr only\n", need);
            return;
        }
        if (log_write_some(fd, line, length) < length || log_write_some(fd, "\n", 1) < 1)
            fprintf(stderr, "[void] session log write incomplete (%zu bytes)\n", need);
        return;
    }
    {
        uint64_t head = atomic_load_explicit(&log_ring_head, memory_order_relaxed);
        size_t at = (size_t)(head % LOG_RING_SIZE);
        size_t first = LOG_RING_SIZE - at;
        if (first > length) first = length;
        memcpy(log_ring + at, line, first);
        if (first < length) memcpy(log_ring, line + first, length - first);
        log_ring[(head + length) % LOG_RING_SIZE] = '\n';
        atomic_store_explicit(&log_ring_head, head + need, memory_order_release);
    }
}

void void_log_open(const char *path)
{
    pthread_once(&log_mode_once, log_mode_init);
    pthread_mutex_lock(&log_lock);
    pthread_mutex_lock(&log_drain_lock);
    log_drain_locked();
    atomic_store_explicit(&log_fd, -1, memory_order_release);
    if (log_file) fclose(log_file);
    log_file = path ? fopen(path, "w") : NULL;
    atomic_store_explicit(&log_fd, log_file ? fileno(log_file) : -1, memory_order_release);
    pthread_mutex_unlock(&log_drain_lock);
    pthread_mutex_unlock(&log_lock);
}

static void log_va(const char *fmt, va_list ap)
{
    char line[2048];
    vsnprintf(line, sizeof line, fmt, ap);
    pthread_once(&log_mode_once, log_mode_init);
    pthread_mutex_lock(&log_lock);
    fprintf(stderr, "%s\n", line);
    if (log_file) log_file_line(line, strlen(line));
#ifdef __ANDROID__
    __android_log_write(ANDROID_LOG_INFO, "TheVoid", line);
#endif
    pthread_mutex_unlock(&log_lock);
}

void void_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    log_va(fmt, ap);
    va_end(ap);
}

void void_log_flush(void)
{
    pthread_once(&log_mode_once, log_mode_init);
    pthread_mutex_lock(&log_lock);
    fflush(stderr);
    log_drain();
    pthread_mutex_unlock(&log_lock);
}

/* ------------------------------------------------------------- dispatch */
typedef struct { uint32_t va; void_fn fn; } slot_t;
static slot_t *table;
static uint32_t table_mask, table_used;
static uint32_t image_lo[64], image_hi[64];
static int image_count;

static inline uint32_t hash_va(uint32_t va) { return (va * 0x9E3779B1u) >> 7; }

static void table_grow(void)
{
    uint32_t capacity = table ? (table_mask + 1) * 2 : 1u << 18;
    slot_t *old = table;
    uint32_t old_capacity = table ? table_mask + 1 : 0;
    table = (slot_t *)calloc(capacity, sizeof *table);
    if (!table) void_fatal("dispatch table allocation failed");
    table_mask = capacity - 1;
    table_used = 0;
    for (uint32_t i = 0; i < old_capacity; ++i)
        if (old[i].va) void_dispatch_add(old[i].va, old[i].fn);
    free(old);
}

/* A direct-mapped cache in front of the table for void_resolve. Indirect
 * calls (C++ virtual calls above all) hit the same few thousand targets over
 * and over, and the table (megabytes) misses the data cache on nearly every
 * probe. Only the thread holding the machine resolves, so plain stores do. */
#define RESOLVE_CACHE_BITS 12
static struct { uint32_t va; void_fn fn; } resolve_cache[1u << RESOLVE_CACHE_BITS];
static inline uint32_t resolve_slot(uint32_t va) { return (va * 0x9E3779B1u) >> (32 - RESOLVE_CACHE_BITS); }

void void_dispatch_add(uint32_t va, void_fn fn)
{
    if (!va) void_fatal("dispatch: VA 0 cannot be registered");
    resolve_cache[resolve_slot(va)].va = 0;   /* a re-registered VA must not keep its old target */
    if (!table || (table_used + 1) * 2 > table_mask + 1) table_grow();
    for (uint32_t i = hash_va(va) & table_mask;; i = (i + 1) & table_mask) {
        if (table[i].va == va) { table[i].fn = fn; return; }
        if (!table[i].va) { table[i].va = va; table[i].fn = fn; ++table_used; return; }
    }
}

void_fn void_dispatch_find(uint32_t va)
{
    if (!va || !table) return NULL;
    for (uint32_t i = hash_va(va) & table_mask;; i = (i + 1) & table_mask) {
        if (table[i].va == va) return table[i].fn;
        if (!table[i].va) return NULL;
    }
}

void void_dispatch_image(uint32_t lo, uint32_t hi)
{
    if (image_count < 64) { image_lo[image_count] = lo; image_hi[image_count] = hi; ++image_count; }
}

static int in_image(uint32_t va)
{
    for (int i = 0; i < image_count; ++i) if (va >= image_lo[i] && va < image_hi[i]) return 1;
    return 0;
}

void void_dispatch_init(void)
{
    for (uint32_t i = 0; i < recomp_dispatch_count; ++i) {
        if (i && recomp_dispatch_table[i].address <= recomp_dispatch_table[i - 1].address)
            void_fatal("dispatch table not strictly sorted at %u", i);
        void_dispatch_add(recomp_dispatch_table[i].address, recomp_dispatch_table[i].func);
    }
    void_log("[void] dispatch: %u lifted entries", recomp_dispatch_count);
}

/* Synthetic VAs. Each thunk owns 16 bytes of a reserved, inaccessible range,
 * so a stray data access through one faults instead of reading garbage. */
#define MAX_THUNKS ((GUEST_THUNK_LIMIT - GUEST_THUNK_BASE) / 16u)
static const char **thunk_names;
static uint32_t thunk_count;

uint32_t void_thunk(void_fn fn, const char *name)
{
    if (!thunk_names) thunk_names = (const char **)calloc(MAX_THUNKS, sizeof *thunk_names);
    if (thunk_count >= MAX_THUNKS) void_fatal("thunk space exhausted");
    uint32_t va = GUEST_THUNK_BASE + 16u * thunk_count;
    thunk_names[thunk_count++] = name;
    void_dispatch_add(va, fn);
    return va;
}

const char *void_thunk_name(uint32_t va)
{
    if (va < GUEST_THUNK_BASE || va >= GUEST_THUNK_BASE + 16u * thunk_count || (va & 15u)) return NULL;
    return thunk_names[(va - GUEST_THUNK_BASE) / 16u];
}

/* x86 recomp_lookup*: the host code ported from Windows asks by kind. */
recomp_func_t recomp_lookup(uint32_t va)
{
    return in_image(va) ? (recomp_func_t)void_dispatch_find(va) : NULL;
}

recomp_func_t recomp_lookup_import(uint32_t va)
{
    return void_thunk_name(va) ? (recomp_func_t)void_dispatch_find(va) : NULL;
}

recomp_func_t recomp_lookup_manual(uint32_t va)
{
    (void)va;
    return NULL;
}

/* VOID_COUNT_THUNKS=1: count guest calls into each host thunk (Win32 and COM
 * methods all go through void_resolve) and log the busiest per frame. */
static int count_thunks = -1;
static uint32_t *thunk_calls;

void void_thunk_stats(uint32_t frames)
{
    if (count_thunks <= 0 || !thunk_calls || !frames) return;
    for (int rank = 0; rank < 12; ++rank) {
        uint32_t best = 0, best_i = 0;
        for (uint32_t i = 0; i < thunk_count; ++i) if (thunk_calls[i] > best) { best = thunk_calls[i]; best_i = i; }
        if (!best) break;
        void_log("[thunks] %8.1f/frame %s", (double)best / frames, thunk_names[best_i]);
        thunk_calls[best_i] = 0;
    }
    memset(thunk_calls, 0, thunk_count * sizeof *thunk_calls);
}

/* VOID_TRACE_CALLS=va[,va...] (hex, up to 8): indirect calls to these guest
 * functions log the object (ECX), the calling function and the EAX returned,
 * whenever the result for that object changes. Only the machine holder runs
 * guest code, so the bookkeeping needs no lock. */
#define TRACE_MAX 8
#define TRACE_OBJECTS 32
static int trace_n = -1;
static uint32_t trace_va[TRACE_MAX];
static void_fn trace_real[TRACE_MAX];
static struct { uint32_t ecx, eax, calls; } trace_obj[TRACE_MAX][TRACE_OBJECTS];

static void trace_call(int k)
{
    uint32_t ecx = g_ecx, caller = g_cur_func;
    if (trace_va[k] == 0x11102B30u) {
        /* Engine CGestures::recognize(callback, count, CVector2<float> *points, float threshold). */
        uint32_t count = MEM32(g_esp + 8), points = MEM32(g_esp + 12), threshold = MEM32(g_esp + 16);
        float t;
        memcpy(&t, &threshold, 4);
        uint32_t callback = MEM32(g_esp + 4);
        void_log("[trace] recognize: %u points at %08X, threshold %g, callback %08X (vtbl[2] %08X)", count, points,
            (double)t, callback, callback ? MEM32(MEM32(callback) + 8) : 0);
        char line[2048];
        size_t n = 0;
        for (uint32_t i = 0; i < count && n < sizeof line - 32; i += count > 48 ? count / 48 : 1) {
            float x, y;
            uint32_t ux = MEM32(points + 8 * i), uy = MEM32(points + 8 * i + 4);
            memcpy(&x, &ux, 4);
            memcpy(&y, &uy, 4);
            n += (size_t)snprintf(line + n, sizeof line - n, " %.0f,%.0f", (double)x, (double)y);
        }
        void_log("[trace] recognize points:%s", line);
        /* Templates: [this+8] count, [this+0xC] array of 0x1C-byte entries, points count +0x14, data +0x18. */
        uint32_t templates = MEM32(ecx + 8), base = MEM32(ecx + 0xC);
        for (uint32_t t = 0; t < templates && t < 3; ++t) {
            uint32_t entry = base + 0x1C * t, pc = MEM32(entry + 0x14), pd = MEM32(entry + 0x18);
            float lo_x = 1e30f, lo_y = 1e30f, hi_x = -1e30f, hi_y = -1e30f;
            for (uint32_t i = 0; i < pc && i < 4096; ++i) {
                float x, y;
                uint32_t ux = MEM32(pd + 8 * i), uy = MEM32(pd + 8 * i + 4);
                memcpy(&x, &ux, 4);
                memcpy(&y, &uy, 4);
                if (x < lo_x) lo_x = x;
                if (x > hi_x) hi_x = x;
                if (y < lo_y) lo_y = y;
                if (y > hi_y) hi_y = y;
            }
            void_log("[trace] template %u of %u: %u points, x %g..%g, y %g..%g, words %08X %08X %08X %08X %08X",
                t, templates, pc, (double)lo_x, (double)hi_x, (double)lo_y, (double)hi_y,
                MEM32(entry), MEM32(entry + 4), MEM32(entry + 8), MEM32(entry + 0xC), MEM32(entry + 0x10));
        }
    }
    uint32_t arg0 = MEM32(g_esp + 4);
    trace_real[k]();
    uint32_t eax = g_eax;
    if (trace_va[k] == 0x11102B30u && arg0) {
        /* The callback keeps the first matching template in [+8] (-1: none); recognize returns true only
         * when a template of another gesture matched too. The gesture class is word 2 of the template. */
        uint32_t first = MEM32(arg0 + 8);
        uint32_t cls = first != 0xFFFFFFFFu ? MEM32(MEM32(ecx + 0xC) + 0x1C * first + 8) : 0xFFFFFFFFu;
        void_log("[trace] recognize -> %u (ambiguous if 1), first template %d, gesture class %d", eax & 0xFF,
            (int)first, (int)cls);
    }
    int i = 0;
    while (i < TRACE_OBJECTS - 1 && trace_obj[k][i].ecx && trace_obj[k][i].ecx != ecx) ++i;
    if (trace_obj[k][i].ecx != ecx || trace_obj[k][i].eax != eax || !trace_obj[k][i].calls) {
        char peek[80] = "";
        if (eax >= 0x10000u && void_vm_readable(eax, 32)) {
            /* What the result points at: printable bytes, '.' for the rest (UTF-16 shows as "n.a.m.e."). */
            size_t n = (size_t)snprintf(peek, sizeof peek, " [");
            for (uint32_t b = 0; b < 32 && n < sizeof peek - 2; ++b) {
                uint8_t c = MEM8(eax + b);
                peek[n++] = (char)(c >= 32 && c < 127 ? c : '.');
            }
            peek[n++] = ']';
            peek[n] = 0;
        }
        void_log("[trace] %08X(ecx=%08X) from %08X -> %08X after %u calls%s", trace_va[k], ecx, caller, eax,
            trace_obj[k][i].calls, peek);
        trace_obj[k][i].ecx = ecx;
        trace_obj[k][i].eax = eax;
        trace_obj[k][i].calls = 0;
    }
    ++trace_obj[k][i].calls;
}

#define TRACE_TRAMPOLINE(k) static void trace_trampoline##k(void) { trace_call(k); }
TRACE_TRAMPOLINE(0) TRACE_TRAMPOLINE(1) TRACE_TRAMPOLINE(2) TRACE_TRAMPOLINE(3)
TRACE_TRAMPOLINE(4) TRACE_TRAMPOLINE(5) TRACE_TRAMPOLINE(6) TRACE_TRAMPOLINE(7)
static const void_fn trace_trampolines[TRACE_MAX] = {
    trace_trampoline0, trace_trampoline1, trace_trampoline2, trace_trampoline3,
    trace_trampoline4, trace_trampoline5, trace_trampoline6, trace_trampoline7,
};

static void_fn trace_wrap(uint32_t va, void_fn fn)
{
    if (trace_n < 0) {
        trace_n = 0;
        const char *env = getenv("VOID_TRACE_CALLS");
        for (char *end; env && *env && trace_n < TRACE_MAX; env = *end ? end + 1 : end) {
            uint32_t v = (uint32_t)strtoul(env, &end, 16);
            if (end == env) break;
            trace_va[trace_n++] = v;
        }
    }
    for (int k = 0; k < trace_n; ++k) {
        if (trace_va[k] != va) continue;
        trace_real[k] = fn;
        return trace_trampolines[k];
    }
    return fn;
}

recomp_func_t void_resolve(uint32_t va)
{
    if (__builtin_expect(count_thunks != 0, 0)) {
        if (count_thunks < 0) {
            const char *env = getenv("VOID_COUNT_THUNKS");
            count_thunks = env && *env == '1';
            if (count_thunks) thunk_calls = (uint32_t *)calloc(MAX_THUNKS, sizeof *thunk_calls);
        }
        if (count_thunks && va >= GUEST_THUNK_BASE && va < GUEST_THUNK_BASE + 16u * thunk_count)
            ++thunk_calls[(va - GUEST_THUNK_BASE) >> 4];
    }
    uint32_t slot = resolve_slot(va);
    if (__builtin_expect(resolve_cache[slot].va == va && va, 1)) return (recomp_func_t)resolve_cache[slot].fn;
    void_fn fn = void_dispatch_find(va);
    if (__builtin_expect(fn != NULL, 1)) {
        if (__builtin_expect(trace_n != 0, 0)) fn = trace_wrap(va, fn);
        resolve_cache[slot].fn = fn;
        resolve_cache[slot].va = va;
        return (recomp_func_t)fn;
    }
    if (va == RECOMP_RETADDR) void_lift_trap(va, "return-address marker used as a call target");
    if (va < 0x10000u) void_lift_trap(va, "null or low guest control-flow target");
    if (in_image(va)) void_lift_trap(va, "unresolved guest control-flow target (not lifted)");
    void_lift_trap(va, "control-flow target outside every lifted image and thunk");
    return NULL;
}

/* ---------------------------------------------------------------- traps */
static atomic_int dumping;

void void_dump_state(const char *why)
{
    void_log("[void] ===== state dump: %s =====", why ? why : "");
    void_log("[void] cur=%08X EAX=%08X ECX=%08X EDX=%08X EBX=%08X ESP=%08X EBP=%08X ESI=%08X EDI=%08X FS=%08X",
        g_cur_func, g_eax, g_ecx, g_edx, g_ebx, g_esp, g_ebp, g_esi, g_edi, g_fs_base);
    void_log("[void] x87 top=%d cw=%04X st0=%g st1=%g flags k=%u a=%08X b=%08X cf=%u",
        g_fp_top, g_fpu_cw, g_st[0], g_st[1], g_flag_k, g_flag_a, g_flag_b, g_flag_cf);
    if (void_vm_readable(g_esp, 64)) {
        void_log("[void] stack %08X: %08X %08X %08X %08X %08X %08X %08X %08X", g_esp,
            MEM32(g_esp), MEM32(g_esp + 4), MEM32(g_esp + 8), MEM32(g_esp + 12),
            MEM32(g_esp + 16), MEM32(g_esp + 20), MEM32(g_esp + 24), MEM32(g_esp + 28));
    }
    char line[1024];
    size_t used = 0;
    uint32_t end = g_enter_idx, count = end < 48 ? end : 48;
    used += (size_t)snprintf(line + used, sizeof line - used, "[void] last entries:");
    for (uint32_t i = end - count; i != end; ++i) {
        used += (size_t)snprintf(line + used, sizeof line - used, " %08X", g_enter_trace[i & (VOID_ENTER_RING - 1)]);
        if (used > sizeof line - 16) { void_log("%s", line); used = 0; line[0] = 0; }
    }
    if (used) void_log("%s", line);
    end = g_icall_trace_idx; count = end < 24 ? end : 24;
    used = 0;
    used += (size_t)snprintf(line + used, sizeof line - used, "[void] last icalls (from->to):");
    for (uint32_t i = end - count; i != end; ++i) {
        uint32_t k = i & (ICALL_TRACE_SIZE - 1);
        const char *name = void_thunk_name(g_icall_trace[k]);
        used += (size_t)snprintf(line + used, sizeof line - used, " %08X->%08X%s%s",
            g_icall_from[k], g_icall_trace[k], name ? ":" : "", name ? name : "");
        if (used > sizeof line - 80) { void_log("%s", line); used = 0; line[0] = 0; }
    }
    if (used) void_log("%s", line);
    void_log_flush();
}

_Noreturn void void_fatal(const char *fmt, ...)
{
    va_list ap;
    char message[1024];
    va_start(ap, fmt);
    vsnprintf(message, sizeof message, fmt, ap);
    va_end(ap);
    void_log("[void] FATAL: %s", message);
    if (!atomic_exchange(&dumping, 1)) void_dump_state(message);
    void_log_flush();
    _exit(70);
}

void void_lift_trap(uint32_t address, const char *instruction)
{
    const char *name = void_thunk_name(address);
    void_fatal("guest trap at %08X%s%s: %s (caller %08X)", address, name ? " " : "", name ? name : "",
        instruction, g_cur_func);
}

/* The shared launcher's crash journal (native/replacements/crash_marker.h):
 * the signal and the first present, read by the launcher at the next start. */
#include "replacements/crash_marker.h"
static int crash_journal = -1;
static struct sigaction earlier[32];
static int earlier_set[32];

/* Async-signal-safe pieces. The handler must not take log_lock or log_drain_lock:
 * the faulted thread may already hold either, and void_dump_state / void_log call
 * into the guest and into stdio. The crash journal above stays a bare pwrite. */
static char *log_put_str(char *p, char *end, const char *text)
{
    while (*text && p < end) *p++ = *text++;
    return p;
}

static char *log_put_u(char *p, char *end, unsigned value)
{
    char tmp[16];
    int n = 0;
    do { tmp[n++] = (char)('0' + value % 10u); value /= 10u; } while (value);
    while (n && p < end) *p++ = tmp[--n];
    return p;
}

static char *log_put_i(char *p, char *end, int value)
{
    unsigned magnitude;
    if (value < 0) {
        p = log_put_str(p, end, "-");
        magnitude = (unsigned)(-(value + 1)) + 1u;
    } else {
        magnitude = (unsigned)value;
    }
    return log_put_u(p, end, magnitude);
}

static char *log_put_hex(char *p, char *end, uintptr_t value)
{
    int shift;
    p = log_put_str(p, end, "0x");
    for (shift = (int)(sizeof(uintptr_t) * 8 - 4); shift >= 0 && p < end; shift -= 4)
        *p++ = "0123456789abcdef"[(value >> shift) & 0xfu];
    return p;
}

static void log_signal_write(int fd, const char *data, size_t length)
{
    size_t done = 0;
    if (fd < 0) return;
    while (done < length) {
        ssize_t n = write(fd, data + done, length - done);
        if (n < 0) {
            if (errno == EINTR) continue;
            return;
        }
        if (n == 0) return;
        done += (size_t)n;
    }
}

static void log_signal_guest_state(int fd)
{
    char line[1024], *p, *end = line + sizeof line - 1;
    static const char *const names[] = {
        "EAX", "ECX", "EDX", "EBX", "ESP", "EBP", "ESI", "EDI", "FS",
        "MXCSR", "CW", "TOP", "flags_k", "flags_a", "flags_b", "flags_cf"
    };
    const uint32_t values[] = {
        g_eax, g_ecx, g_edx, g_ebx, g_esp, g_ebp, g_esi, g_edi, g_fs_base,
        g_mxcsr, g_fpu_cw, (uint32_t)g_fp_top, g_flag_k, g_flag_a, g_flag_b, g_flag_cf
    };
    p = log_put_str(line, end, "[void] guest registers:");
    for (unsigned i = 0; i < sizeof values / sizeof values[0]; ++i) {
        p = log_put_str(p, end, " ");
        p = log_put_str(p, end, names[i]);
        p = log_put_str(p, end, "=");
        p = log_put_hex(p, end, values[i]);
    }
    *p++ = '\n';
    log_signal_write(fd, line, (size_t)(p - line));
    log_signal_write(STDERR_FILENO, line, (size_t)(p - line));
    uint32_t last = g_enter_idx, count = last < 48 ? last : 48;
    p = log_put_str(line, end, "[void] last entries:");
    for (uint32_t i = last - count; i != last; ++i) {
        p = log_put_str(p, end, " ");
        p = log_put_hex(p, end, g_enter_trace[i & (VOID_ENTER_RING - 1)]);
    }
    *p++ = '\n';
    log_signal_write(fd, line, (size_t)(p - line));
    log_signal_write(STDERR_FILENO, line, (size_t)(p - line));
    last = g_icall_trace_idx;
    count = last < 24 ? last : 24;
    p = log_put_str(line, end, "[void] last icalls (from->to):");
    for (uint32_t i = last - count; i != last; ++i) {
        uint32_t k = i & (ICALL_TRACE_SIZE - 1);
        p = log_put_str(p, end, " ");
        p = log_put_hex(p, end, g_icall_from[k]);
        p = log_put_str(p, end, "->");
        p = log_put_hex(p, end, g_icall_trace[k]);
    }
    *p++ = '\n';
    log_signal_write(fd, line, (size_t)(p - line));
    log_signal_write(STDERR_FILENO, line, (size_t)(p - line));
}

static void on_signal(int signo, siginfo_t *info, void *context)
{
    int saved = errno;
    char line[160];
    char *p = line;
    char *end = line + sizeof line - 1;
    int fd;
    (void)context;
    /* First, and with nothing but pwrite: the launcher's journal of this
     * edition (PORT_CRASH_JOURNAL) names the signal at the next start on an
     * Android without exit reasons (API < 30). */
    port_crash_marker_signal(crash_journal, signo);
    fd = atomic_load_explicit(&log_fd, memory_order_acquire);
    log_drain_from_signal(fd);
    p = log_put_str(p, end, "[void] host signal ");
    p = log_put_u(p, end, (unsigned)signo);
    p = log_put_str(p, end, " code ");
    p = log_put_i(p, end, info ? info->si_code : 0);
    p = log_put_str(p, end, " at ");
    p = log_put_hex(p, end, info ? (uintptr_t)info->si_addr : 0);
    p = log_put_str(p, end, " cur ");
    p = log_put_hex(p, end, g_cur_func);
    p = log_put_str(p, end, " esp ");
    p = log_put_hex(p, end, g_esp);
    *p++ = '\n';
    log_signal_write(fd, line, (size_t)(p - line));
    log_signal_write(STDERR_FILENO, line, (size_t)(p - line));
    if (!atomic_exchange_explicit(&dumping, 1, memory_order_relaxed))
        log_signal_guest_state(fd);
    /* Back to the handler that was there (Android's debuggerd: the tombstone
     * and, from API 30, the system's native-crash exit reason). A fault runs
     * into it again at the same instruction; a signal that was sent is raised. */
    if (signo > 0 && signo < (int)(sizeof earlier / sizeof earlier[0]) && earlier_set[signo])
        sigaction(signo, &earlier[signo], NULL);
    else
        signal(signo, SIG_DFL);
    if (!info || info->si_code <= 0 || signo == SIGABRT) raise(signo);
    errno = saved;
}

void void_crash_first_present(void)
{
    static int marked;
    if (marked) return;
    marked = 1;
    port_crash_marker_present(crash_journal);
}

void void_install_fault_handlers(void)
{
    if (crash_journal < 0) crash_journal = port_crash_marker_open();
    static char alt[256 * 1024];
    stack_t ss = { .ss_sp = alt, .ss_size = sizeof alt, .ss_flags = 0 };
    sigaltstack(&ss, NULL);
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_sigaction = on_signal;
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
    sigemptyset(&sa.sa_mask);
    int signals[] = { SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT };
    for (size_t i = 0; i < sizeof signals / sizeof signals[0]; ++i) {
        int s = signals[i];
        if (sigaction(s, &sa, &earlier[s]) == 0 && earlier[s].sa_sigaction != on_signal) earlier_set[s] = 1;
    }
}

/* ---------------------------------------------------------------- CPUID */
/* Captured on the Windows PC the x86 build was validated on (Ryzen 7 5700X),
 * so the guest picks the same MMX/SSE/SSE2 library paths it ran there. */
static const uint32_t cpuid_table[][5] = {
    {0x00000000u, 0x00000010u, 0x68747541u, 0x444D4163u, 0x69746E65u},
    {0x00000001u, 0x00A20F12u, 0x08100800u, 0x7EF8320Bu, 0x178BFBFFu},
    {0x00000007u, 0x00000000u, 0x219C97A9u, 0x0040068Cu, 0x00000010u},
    {0x80000000u, 0x80000023u, 0x68747541u, 0x444D4163u, 0x69746E65u},
    {0x80000001u, 0x00A20F12u, 0x20000000u, 0x75C237FFu, 0x2FC3FBFFu},
    {0x80000002u, 0x20444D41u, 0x657A7952u, 0x2037206Eu, 0x30303735u},
    {0x80000003u, 0x2D382058u, 0x65726F43u, 0x6F725020u, 0x73736563u},
    {0x80000004u, 0x2020726Fu, 0x20202020u, 0x20202020u, 0x00202020u},
    {0x80000005u, 0xFF40FF40u, 0xFF40FF40u, 0x20080140u, 0x20080140u},
    {0x80000006u, 0x48002200u, 0x68004200u, 0x02006140u, 0x01009140u},
};

int void_lift32_span(uintptr_t memory, unsigned bytes, unsigned write, uint32_t pc)
{
    uintptr_t offset=memory-(uintptr_t)ADDR(0);
    if (offset > UINT32_MAX || (uint64_t)offset+bytes > UINT64_C(0x100000000) ||
        (write ? !void_vm_writable((uint32_t)offset,bytes) :
                 !void_vm_readable((uint32_t)offset,bytes))) {
        void_lift_trap(pc,"x87 environment requires a complete readable/writable image");
        return 0;
    }
    return 1;
}

void void_cpuid(uint32_t leaf, uint32_t subleaf)
{
    (void)subleaf;
    for (size_t i = 0; i < sizeof cpuid_table / sizeof cpuid_table[0]; ++i) {
        if (cpuid_table[i][0] == leaf) {
            g_eax = cpuid_table[i][1]; g_ebx = cpuid_table[i][2];
            g_ecx = cpuid_table[i][3]; g_edx = cpuid_table[i][4];
            return;
        }
    }
    g_eax = g_ebx = g_ecx = g_edx = 0;
}

/* ----------------------------------------------------------- FPREM/FPREM1 */
/* The x86 host executed the real instruction on the two doubles; here the
 * same double-model operation is computed exactly: the IEEE remainder of two
 * doubles is exact, and so is the partial-remainder step for exponent gaps
 * below 64, which is every case the Windows host accepted. */
void void_fpu_remainder(uint32_t address, int nearest)
{
    if (g_fp_top < 2 || g_fp_top > 8 || (nearest != 0 && nearest != 1))
        void_lift_trap(address, "unsupported FPREM stack/control word");
    double x = g_st[0], y = g_st[1];
    uint16_t status = 0;
    if (isnan(y) || isnan(x)) {
        /* Quiet an SNaN, then keep the larger fraction. Equal fractions keep
         * the positive NaN. A single NaN operand is that value, quieted. */
        uint64_t xb, yb;
        memcpy(&xb, &x, sizeof xb);
        memcpy(&yb, &y, sizeof yb);
        int xn = (xb & 0x7ff0000000000000ull) == 0x7ff0000000000000ull && (xb & 0x000fffffffffffffull);
        int yn = (yb & 0x7ff0000000000000ull) == 0x7ff0000000000000ull && (yb & 0x000fffffffffffffull);
        uint64_t bits;
        if (xn && yn) {
            xb |= 0x0008000000000000ull;
            yb |= 0x0008000000000000ull;
            uint64_t fx = xb & 0x000fffffffffffffull, fy = yb & 0x000fffffffffffffull;
            if (fx != fy) bits = fx > fy ? xb : yb;
            else if ((xb ^ yb) & 0x8000000000000000ull) bits = (xb & 0x8000000000000000ull) ? yb : xb;
            else bits = xb;
        } else {
            bits = (xn ? xb : yb) | 0x0008000000000000ull;
        }
        memcpy(&g_st[0], &bits, sizeof bits);
        g_st_i64[0] = 0;
        void_fpu_cmp = (int)0x10000u;
        return;
    }
    if (isinf(x) || y == 0.0) {
        /* Masked invalid operation: the x87 "real indefinite" QNaN. */
        uint64_t indefinite = 0xFFF8000000000000ull;
        memcpy(&g_st[0], &indefinite, sizeof indefinite);
        g_st_i64[0] = 0;
        void_fpu_cmp = (int)0x10000u;
        return;
    }
    if (isinf(y) || x == 0.0) {
        g_st_i64[0] = 0;          /* x unchanged, quotient 0 */
        void_fpu_cmp = (int)0x10000u;
        return;
    }
    int ex, ey;
    frexp(x, &ex); frexp(y, &ey);
    if (ex - ey < 64) {
        /* fmod and remainder are exact in IEEE arithmetic. The quotient's
         * low three bits (C0 C3 C1 = Q2 Q1 Q0) come from the exact truncated
         * remainder modulo 8|y|: r8 - rt = q8 * y with q8 in 0..7, so the
         * rounded division is within an ulp of a small integer. */
        double rt = fmod(x, y);
        double r8 = fmod(x, 8.0 * y);
        if (isinf(8.0 * y)) r8 = x;   /* |y| near DBL_MAX: |q| < 8 already */
        uint32_t q = (uint32_t)nearbyint(fabs((r8 - rt) / y)) & 7u;
        double r = rt;
        if (nearest) {
            double rn = remainder(x, y);
            if (rn != rt) q = (q + 1u) & 7u;  /* quotient rounded away from zero */
            r = rn;
        }
        if (q & 1u) status |= 0x0200u;   /* C1 = Q0 */
        if (q & 2u) status |= 0x4000u;   /* C3 = Q1 */
        if (q & 4u) status |= 0x0100u;   /* C0 = Q2 */
        g_st[0] = r;
    } else {
        /* Partial reduction (C2 = 1): reduce by y * 2^(D - N), N in 32..63,
         * exactly; callers loop until C2 clears, and the remainder they reach
         * is the same exact fmod/remainder whichever N the hardware used. */
        int n = 32 + ((ex - ey) & 31);
        g_st[0] = fmod(x, ldexp(y, ex - ey - n));
        status |= 0x0400u;
    }
    g_st_i64[0] = 0;
    void_fpu_cmp = (int)(0x10000u | status);
}
