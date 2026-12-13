"""Production machine hand-off, critical-section ownership and file-yield checks.

The C programs paste functions out of android/host/threads.c and android/host/files.c
and run them with pthreads on this machine. A second program pastes the
pre-change machine lock saved in build/session-20261130/runtime-before and
shows that the same queue broadcasts. Android API 26 objects are compiled
for both edition defines and are not executed (no device).
"""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / "build/session-20261130/runtime-before"
OUT = ROOT / "build/session-20261130/runtime-handoff"
NDK = Path(__import__("os").environ.get(
    "ANDROID_NDK", Path.home() / "AppData/Local/Android/Sdk/ndk/27.2.12479018"))
CLANG = NDK / "toolchains/llvm/prebuilt/windows-x86_64/bin/clang.exe"
THREADS = ROOT / "android/host/threads.c"
FILES = ROOT / "android/host/files.c"

UNCHANGED = (
    "void void_machine_enter(void)",
    "void void_machine_leave(void)",
    "void void_blocking_begin(void)",
    "void void_blocking_end(void)",
    "static void yield_hook(void)",
    "static void pin_guest_thread(void)",
    "void void_host_thread_init(void)",
    "static void *thread_main(void *arg)",
)


def extract(source, signature):
    start = source.find(signature)
    if start < 0 or (start and source[start - 1] not in "\n"):
        raise AssertionError("missing " + signature)
    brace = source.find("{", start)
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError("unclosed " + signature)


def typedef(source, name):
    start = source.index(f"typedef struct {name} {{")
    end = source.index(f"}} {name};", start) + len(f"}} {name};")
    return source[start:end]


def export_body(source, name):
    token = f"WINAPI_EXPORT(K32, {name},"
    brace = source.index("{", source.index(token))
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[brace:index + 1]
    raise AssertionError(name)


HANDOFF_HEAD = r'''
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "CHECK failed line %d: %s\n", __LINE__, #x); abort(); } } while (0)
typedef struct { uint32_t mark; } void_regs;
typedef struct void_thread {
    void_regs regs;
    int depth;
    uint32_t id;
    pthread_cond_t machine_cond, cs_cond_self;
} void_thread;
static __thread void_thread *t_self;
static void_thread *machine_owner;
static pthread_mutex_t mlock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t mcond = PTHREAD_COND_INITIALIZER;
static uint64_t ticket_next, ticket_serving;
static int wake_legacy = -1;
static __thread uint64_t t_lock_wait_ns;
static uint32_t g_cur_func;
static uint8_t guest[1024];
#define MEM32(a) (*(uint32_t *)(guest + (uint32_t)(a)))
static unsigned stat_signals, stat_broadcasts, stat_waits;
static unsigned save_count, load_count;
static int (*raw_cond_signal)(pthread_cond_t *) = pthread_cond_signal;
static int (*raw_cond_broadcast)(pthread_cond_t *) = pthread_cond_broadcast;
static int (*raw_cond_wait)(pthread_cond_t *, pthread_mutex_t *) = pthread_cond_wait;
static int counted_signal(pthread_cond_t *cond) { ++stat_signals; return raw_cond_signal(cond); }
static int counted_broadcast(pthread_cond_t *cond) { ++stat_broadcasts; return raw_cond_broadcast(cond); }
static int counted_wait(pthread_cond_t *cond, pthread_mutex_t *mutex) {
    ++stat_waits; return raw_cond_wait(cond, mutex);
}
#define pthread_cond_signal counted_signal
#define pthread_cond_broadcast counted_broadcast
#define pthread_cond_wait counted_wait
static _Noreturn void void_fatal(const char *message) { fprintf(stderr, "fatal %s\n", message); abort(); }
static void void_log(const char *format, ...) { (void)format; }
static uint32_t void_thread_id(void) { return t_self->id; }
static void void_regs_save(void_regs *regs) { regs->mark = 0xA11u; ++save_count; }
static void void_regs_load(const void_regs *regs) { CHECK(regs->mark == 0xA11u); ++load_count; }
'''

HANDOFF_TAIL = r'''
static void thread_init(void_thread *thread, uint32_t id)
{
    memset(thread, 0, sizeof *thread);
    thread->id = id;
    CHECK(!pthread_cond_init(&thread->machine_cond, NULL));
    CHECK(!pthread_cond_init(&thread->cs_cond_self, NULL));
    t_self = thread;
}
static void enter(void)
{
    CHECK(t_self->depth == 0);
    t_self->depth = 1;
    machine_acquire();
    own_machine(t_self);
}
static void leave(void)
{
    CHECK(t_self->depth == 1);
    own_machine(NULL);
    machine_release();
    t_self->depth = 0;
}
static int waiter_count(void)
{
    int count = 0;
    pthread_mutex_lock(&mlock);
    for (machine_waiter *waiter = machine_waiters; waiter; waiter = waiter->next) ++count;
    pthread_mutex_unlock(&mlock);
    return count;
}
static void wait_until(int (*ready)(void))
{
    uint64_t start = now_ns();
    while (!ready()) {
        if (now_ns() - start > 2000000000ull) { fprintf(stderr, "timeout\n"); abort(); }
        sched_yield();
    }
}
static int gate_value, fifo_n, fifo_order[3];
static int fifo_ready(void) { return waiter_count() >= gate_value; }
static void *fifo_worker(void *arg)
{
    unsigned index = (unsigned)(uintptr_t)arg;
    void_thread self;
    thread_init(&self, 0x200 + index * 4);
    while ((unsigned)__atomic_load_n(&gate_value, __ATOMIC_ACQUIRE) <= index) sched_yield();
    enter();
    fifo_order[fifo_n++] = (int)index;
    leave();
    return NULL;
}
static void scenario_fifo(int legacy, unsigned *signals, unsigned *broadcasts)
{
    wake_legacy = legacy;
    ticket_next = ticket_serving = 0;
    machine_waiters = NULL;
    machine_owner = NULL;
    stat_signals = stat_broadcasts = stat_waits = 0;
    fifo_n = 0;
    gate_value = 0;
    void_thread main_thread;
    thread_init(&main_thread, 0x100);
    enter();
    pthread_t threads[3];
    for (uintptr_t i = 0; i < 3; ++i) CHECK(!pthread_create(&threads[i], NULL, fifo_worker, (void *)i));
    for (int i = 1; i <= 3; ++i) { gate_value = i; wait_until(fifo_ready); }
    leave();
    for (int i = 0; i < 3; ++i) CHECK(!pthread_join(threads[i], NULL));
    CHECK(fifo_n == 3 && fifo_order[0] == 0 && fifo_order[1] == 1 && fifo_order[2] == 2);
    CHECK(ticket_next == ticket_serving && !machine_waiters && !machine_owner);
    *signals = stat_signals;
    *broadcasts = stat_broadcasts;
    printf("fifo legacy=%d signals=%u broadcasts=%u waits=%u\n", legacy, stat_signals, stat_broadcasts, stat_waits);
}

#define HAMMER_THREADS 4
#define HAMMER_ROUNDS 200
static unsigned hammer_entered[HAMMER_THREADS];
static void *hammer_worker(void *arg)
{
    unsigned index = (unsigned)(uintptr_t)arg;
    void_thread self;
    thread_init(&self, 0x400 + index * 4);
    enter();
    for (unsigned i = 0; i < HAMMER_ROUNDS; ++i) {
        cs_enter(256);
        CHECK(MEM32(256 + 12) == self.id);
        CHECK(MEM32(256 + 8) >= 1);
        if ((i & 31u) == 0) {
            void_blocking_begin();
            sched_yield();
            void_blocking_end();
            CHECK(MEM32(256 + 12) == self.id);
        }
        cs_leave(256);
        hammer_entered[index]++;
    }
    leave();
    return NULL;
}

static int cs_waiters_ready(void) { return __atomic_load_n(&cs_waiters, __ATOMIC_ACQUIRE) >= 1; }
static int b_got;
static void *cs_partner(void *arg)
{
    (void)arg;
    void_thread self;
    thread_init(&self, 0x320);
    enter();
    cs_enter(64);
    CHECK(MEM32(64 + 12) == self.id && MEM32(64 + 8) == 1 && MEM32(64 + 4) == 0);
    b_got = 1;
    cs_leave(64);
    leave();
    return NULL;
}
static int other_got;
static void *other_section(void *arg)
{
    (void)arg;
    void_thread self;
    thread_init(&self, 0x330);
    enter();
    cs_enter(192);
    other_got = 1;
    CHECK(MEM32(192 + 12) == self.id);
    cs_leave(192);
    leave();
    return NULL;
}

static int age_n, age_order[2];
static int age_ready(void) { return __atomic_load_n(&cs_waiters, __ATOMIC_ACQUIRE) >= age_n; }
static void *age_worker(void *arg)
{
    uint32_t id = (uint32_t)(uintptr_t)arg;
    void_thread self;
    thread_init(&self, id);
    enter();
    cs_enter(320);
    age_order[age_n++] = (int)id;
    cs_leave(320);
    leave();
    return NULL;
}

static unsigned progress[2];
static void *yield_worker(void *arg)
{
    unsigned index = (unsigned)(uintptr_t)arg;
    void_thread self;
    thread_init(&self, 0x500 + index * 4);
    for (unsigned i = 0; i < 100; ++i) {
        enter();
        yield_hook();
        progress[index]++;
        leave();
    }
    return NULL;
}

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    unsigned targeted_signals, targeted_broadcasts, legacy_signals, legacy_broadcasts;
    scenario_fifo(0, &targeted_signals, &targeted_broadcasts);
    scenario_fifo(1, &legacy_signals, &legacy_broadcasts);
    /* Three waiters are each signalled once. The fourth release finds nobody
     * and does not signal. Legacy mode broadcasts on every release, including
     * that last one. */
    CHECK(targeted_broadcasts == 0 && targeted_signals == 3);
    CHECK(legacy_signals == 0 && legacy_broadcasts == 4);
    printf("avoided broadcasts on the same hand-off: %u\n", legacy_broadcasts - targeted_broadcasts);

    wake_legacy = 0;
    ticket_next = ticket_serving = 0;
    machine_waiters = NULL;
    memset(guest, 0, sizeof guest);
    void_thread self;
    thread_init(&self, 0x300);
    enter();
    CHECK(machine_owner == t_self);
    unsigned saves = save_count, loads = load_count;
    void_blocking_begin();
    CHECK(machine_owner == NULL && save_count == saves + 1);
    void_blocking_end();
    CHECK(machine_owner == t_self && load_count == loads + 1 && t_self->regs.mark == 0xA11u);

    cs_enter(128);
    cs_enter(128);
    CHECK(MEM32(128 + 8) == 2 && MEM32(128 + 4) == 1 && MEM32(128 + 12) == self.id);
    cs_leave(128);
    CHECK(MEM32(128 + 8) == 1 && MEM32(128 + 4) == 0 && MEM32(128 + 12) == self.id);
    cs_leave(128);
    CHECK(MEM32(128 + 12) == 0 && MEM32(128 + 8) == 0 && MEM32(128 + 4) == 0xFFFFFFFFu);

    cs_enter(160);
    self.id = 999;
    cs_leave(160);
    CHECK(MEM32(160 + 12) == 0x300 && MEM32(160 + 8) == 1);
    self.id = 0x300;
    cs_leave(160);
    CHECK(!MEM32(160 + 12));

    stat_signals = stat_broadcasts = 0;
    cs_enter(64);
    pthread_t partner;
    CHECK(!pthread_create(&partner, NULL, cs_partner, NULL));
    void_blocking_begin();
    wait_until(cs_waiters_ready);
    void_blocking_end();
    stat_signals = stat_broadcasts = 0;
    cs_leave(64);
    CHECK(MEM32(64 + 12) == 0x320 && MEM32(64 + 8) == 1 && MEM32(64 + 4) == 0);
    CHECK(stat_signals == 1 && stat_broadcasts == 0);
    cs_enter(64);
    CHECK(b_got == 1 && MEM32(64 + 12) == self.id);
    cs_leave(64);
    leave();
    CHECK(!pthread_join(partner, NULL));
    CHECK(ticket_next == ticket_serving && !cs_waiters && !cs_waiter_list);

    self.id = 0x300;
    enter();
    stat_signals = stat_broadcasts = 0;
    cs_enter(192);
    pthread_t other;
    CHECK(!pthread_create(&other, NULL, other_section, NULL));
    void_blocking_begin();
    wait_until(cs_waiters_ready);
    void_blocking_end();
    stat_signals = stat_broadcasts = 0;
    cs_enter(224);
    cs_leave(224);
    CHECK(stat_signals == 0 && stat_broadcasts == 0 && !other_got);
    cs_leave(192);
    CHECK(stat_signals == 1 && MEM32(192 + 12) == 0x330);
    leave();
    CHECK(!pthread_join(other, NULL));
    CHECK(other_got == 1 && !MEM32(192 + 12) && !cs_waiters);

    /* Legacy policy: the section is freed and the shared condition is broadcast. */
    wake_legacy = 1;
    ticket_next = ticket_serving = 0;
    b_got = 0;
    stat_signals = stat_broadcasts = 0;
    memset(guest, 0, sizeof guest);
    self.id = 0x300;
    enter();
    cs_enter(64);
    CHECK(!pthread_create(&partner, NULL, cs_partner, NULL));
    void_blocking_begin();
    wait_until(cs_waiters_ready);
    void_blocking_end();
    stat_signals = stat_broadcasts = 0;
    cs_leave(64);
    CHECK(MEM32(64 + 12) == 0 && MEM32(64 + 4) == 0xFFFFFFFFu);
    CHECK(stat_broadcasts >= 1 && stat_signals == 0);
    leave();
    CHECK(!pthread_join(partner, NULL));
    CHECK(b_got == 1);
    wake_legacy = 0;

    /* Two waiters, registered in order. The release must name the older one. */
    age_n = 0;
    ticket_next = ticket_serving = 0;
    memset(guest, 0, sizeof guest);
    self.id = 0x300;
    enter();
    cs_enter(320);
    pthread_t older, newer;
    CHECK(!pthread_create(&older, NULL, age_worker, (void *)(uintptr_t)0x610));
    age_n = 1;
    void_blocking_begin();
    wait_until(age_ready);
    void_blocking_end();
    CHECK(!pthread_create(&newer, NULL, age_worker, (void *)(uintptr_t)0x620));
    age_n = 2;
    void_blocking_begin();
    wait_until(age_ready);
    void_blocking_end();
    age_n = 0;
    cs_leave(320);
    CHECK(MEM32(320 + 12) == 0x610 && MEM32(320 + 8) == 1 && MEM32(320 + 4) == 0);
    leave();
    CHECK(!pthread_join(older, NULL) && !pthread_join(newer, NULL));
    CHECK(age_order[0] == 0x610 && age_order[1] == 0x620);
    CHECK(!MEM32(320 + 12) && !cs_waiters && !cs_waiter_list);

    memset(hammer_entered, 0, sizeof hammer_entered);
    ticket_next = ticket_serving = 0;
    memset(guest, 0, sizeof guest);
    pthread_t hammers[HAMMER_THREADS];
    for (uintptr_t i = 0; i < HAMMER_THREADS; ++i)
        CHECK(!pthread_create(&hammers[i], NULL, hammer_worker, (void *)i));
    for (int i = 0; i < HAMMER_THREADS; ++i) CHECK(!pthread_join(hammers[i], NULL));
    for (int i = 0; i < HAMMER_THREADS; ++i) CHECK(hammer_entered[i] == HAMMER_ROUNDS);
    CHECK(!MEM32(256 + 12) && !cs_waiters && !cs_waiter_list && ticket_next == ticket_serving);

    progress[0] = progress[1] = 0;
    ticket_next = ticket_serving = 0;
    pthread_t yields[2];
    CHECK(!pthread_create(&yields[0], NULL, yield_worker, (void *)(uintptr_t)0));
    CHECK(!pthread_create(&yields[1], NULL, yield_worker, (void *)(uintptr_t)1));
    CHECK(!pthread_join(yields[0], NULL) && !pthread_join(yields[1], NULL));
    CHECK(progress[0] == 100 && progress[1] == 100 && ticket_next == ticket_serving);
    printf("PASS runtime handoff\n");
    return 0;
}
'''

OLD_TAIL = r'''
static void thread_init(void_thread *thread, uint32_t id)
{
    memset(thread, 0, sizeof *thread);
    thread->id = id;
    t_self = thread;
}
static void enter(void)
{
    CHECK(t_self->depth == 0);
    t_self->depth = 1;
    machine_acquire();
}
static void leave(void)
{
    CHECK(t_self->depth == 1);
    machine_release();
    t_self->depth = 0;
}
static int gate_value, fifo_n, fifo_order[3];
static int waiters_waiting(void)
{
    return __atomic_load_n(&ticket_next, __ATOMIC_RELAXED) > __atomic_load_n(&ticket_serving, __ATOMIC_RELAXED) + (uint64_t)gate_value;
}
static void wait_until(int (*ready)(void))
{
    uint64_t start = now_ns();
    while (!ready()) {
        if (now_ns() - start > 2000000000ull) { fprintf(stderr, "timeout\n"); abort(); }
        sched_yield();
    }
}
static void *fifo_worker(void *arg)
{
    unsigned index = (unsigned)(uintptr_t)arg;
    void_thread self;
    thread_init(&self, 0x200 + index * 4);
    while ((unsigned)__atomic_load_n(&gate_value, __ATOMIC_ACQUIRE) <= index) sched_yield();
    enter();
    fifo_order[fifo_n++] = (int)index;
    leave();
    return NULL;
}
int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    (void)machine_owner; (void)wake_legacy; (void)g_cur_func; (void)guest;
    void_thread main_thread;
    thread_init(&main_thread, 0x100);
    enter();
    pthread_t threads[3];
    for (uintptr_t i = 0; i < 3; ++i) CHECK(!pthread_create(&threads[i], NULL, fifo_worker, (void *)i));
    for (int i = 0; i < 3; ++i) { gate_value = i + 1; wait_until(waiters_waiting); }
    leave();
    for (int i = 0; i < 3; ++i) CHECK(!pthread_join(threads[i], NULL));
    CHECK(fifo_n == 3 && fifo_order[0] == 0 && fifo_order[1] == 1 && fifo_order[2] == 2);
    CHECK(ticket_next == ticket_serving);
    CHECK(stat_signals == 0 && stat_broadcasts == 4);
    printf("before-bytes broadcasts=%u signals=%u\n", stat_broadcasts, stat_signals);
    printf("PASS before-bytes broadcast\n");
    return 0;
}
'''

FILE_HEAD = r'''
#define _FILE_OFFSET_BITS 64
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sched.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "CHECK failed line %d: %s\n", __LINE__, #x); abort(); } } while (0)
#define ERROR_FILE_NOT_FOUND_ 2u
#define ERROR_PATH_NOT_FOUND_ 3u
#define ERROR_ACCESS_DENIED_ 5u
#define ERROR_INVALID_HANDLE_ 6u
#define ERROR_NOT_ENOUGH_MEMORY_ 8u
#define ERROR_FILE_EXISTS_ 80u
#define ERROR_INVALID_PARAMETER_ 87u
typedef struct {
    int fd, std_stream, is_dir, delete_on_close, shared, alive, writes_pending;
    char *host_path;
    int64_t pos;
    char line[8];
    size_t line_len;
} file_t;
static uint8_t guest[262144];
static uint32_t g_esp;
static int machine_held_early = 1, guest_unheld;
static void *guest_ptr(uint32_t address)
{
    if (!machine_held_early) guest_unheld = 1;
    return guest + address;
}
#define MEM32(a) (*(uint32_t *)guest_ptr((uint32_t)(a)))
#define GPTR(a) guest_ptr((uint32_t)(a))
#define ARG(i) MEM32(g_esp + 4u + 4u * (uint32_t)(i))
typedef struct void_object { void *data; } void_object;
static file_t live;
static file_t *heap, *dead;
static int refs = 1;
static int heap_fd_closes, destroy_count, close_during_yield, require_alive, decoy_fd = -1, recycled_fd = -1;
static char decoy_path[512];
static uint32_t scramble_at;
static int machine_held = 1, in_yield, yields, saw_unheld, expect_pin, watch_stop;
static pthread_mutex_t file_mutation_lock = PTHREAD_MUTEX_INITIALIZER;
static int view_refreshes;
typedef struct pending_resize { dev_t dev; ino_t ino; struct pending_resize *next; } pending_resize;
static pending_resize *file_resizes;
static int mapping_resizing(dev_t dev, ino_t ino) { (void)dev; (void)ino; return 0; }
static int views_prevent_shrink(dev_t dev, ino_t ino, uint64_t size) { (void)dev; (void)ino; (void)size; return 0; }
static void file_views_changed(file_t *file, uint64_t start, uint64_t end)
{
    CHECK(machine_held && file->fd >= 0 && start < end);
    if (expect_pin) CHECK(refs >= 2);
    ++view_refreshes;
}
static uint32_t saved_esp, last_error;
static int files_changed;
static int trunc_held, trunc_unheld, unlink_held, unlink_unheld;
#undef ftruncate
#undef unlink
static int libc_ftruncate(int fd, off_t length) { return ftruncate(fd, length); }
static int libc_unlink(const char *path) { return unlink(path); }
static int (*real_ftruncate)(int, off_t) = libc_ftruncate;
static int (*real_unlink)(const char *) = libc_unlink;
static int vm_ok = 1;
static int void_vm_writable(uint32_t address, uint32_t size)
{
    (void)address; (void)size;
    return vm_ok;
}
static void release_ref(int from_yield)
{
    if (!heap || refs <= 0) return;
    if (--refs > 0) return;
    file_t *obj = heap;
    obj->alive = 0;
    dead = obj;
    heap = NULL;
    ++destroy_count;
    if (obj->shared || obj->std_stream) {
        if (from_yield && decoy_fd >= 0) obj->fd = decoy_fd;
        return;
    }
    int n = obj->fd;
    if (n < 0) return;
    close(n);
    ++heap_fd_closes;
    if (!from_yield || !decoy_path[0]) return;
    int d = open(decoy_path, O_RDONLY);
    CHECK(d >= 0);
    if (d != n) { CHECK(dup2(d, n) == n); close(d); }
    recycled_fd = n;
}
static file_t *file_get(uint32_t handle)
{
    if (heap) return refs > 0 ? heap : NULL;
    return (handle == 1 || handle == 2) && refs > 0 ? &live : NULL;
}
static uint32_t void_handle_dup(uint32_t handle)
{
    if (heap) { if (refs <= 0) return 0; ++refs; return 2; }
    if (handle == 1 && refs > 0) { ++refs; return 2; }
    return 0;
}
static int void_handle_close(uint32_t handle)
{
    if (heap) { release_ref(0); return 1; }
    if ((handle == 1 || handle == 2) && refs > 0) --refs;
    return 1;
}
static void void_set_last_error(uint32_t error) { last_error = error; }
static void void_files_changed(void) { ++files_changed; }
static char *to_host(const char *path, int *parent, int *leaf)
{
    (void)parent; (void)leaf;
    return path ? strdup(path) : NULL;
}
static void console_write(file_t *file, const uint8_t *data, uint32_t size)
{
    (void)file; (void)data; (void)size;
}
static void void_blocking_begin(void)
{
    CHECK(machine_held == 1);
    if (expect_pin) CHECK(refs >= 2);
    machine_held = machine_held_early = 0;
    in_yield = 1;
    ++yields;
    saved_esp = g_esp;
    g_esp = 0;
    errno = EBUSY;
    if (scramble_at) {
        uint32_t at = scramble_at;
        scramble_at = 0;
        *(uint32_t *)(guest + at) = 0;
        *(uint32_t *)(guest + at + 4) = 0;
    }
    if (close_during_yield) {
        close_during_yield = 0;
        release_ref(1);
        if (expect_pin) CHECK(refs >= 1 && heap && heap->alive);
    }
}
static void void_blocking_end(void)
{
    CHECK(machine_held == 0);
    g_esp = saved_esp;
    errno = EBUSY;
    in_yield = 0;
    machine_held = machine_held_early = 1;
}
static int yield_ftruncate(int fd, off_t length)
{
    if (machine_held) ++trunc_held; else ++trunc_unheld;
    if (!machine_held) {
        for (int i = 0; i < 2000 && !saw_unheld; ++i) usleep(1000);
    }
    return real_ftruncate(fd, length);
}
static int yield_unlink(const char *path)
{
    if (machine_held) ++unlink_held; else ++unlink_unheld;
    if (!machine_held) {
        for (int i = 0; i < 2000 && !saw_unheld; ++i) usleep(1000);
    }
    return real_unlink(path);
}
#define ftruncate yield_ftruncate
#define unlink yield_unlink
static ssize_t probe_pwrite(int fd, const void *buf, size_t count, off_t offset)
{
    off_t was = lseek(fd, 0, SEEK_CUR);
    if (lseek(fd, offset, SEEK_SET) < 0) return -1;
    ssize_t put = write(fd, buf, count);
    int saved = errno;
    if (was >= 0) lseek(fd, was, SEEK_SET);
    errno = saved;
    return put;
}
#define pwrite probe_pwrite
static ssize_t libc_read(int fd, void *buf, size_t count) { return read(fd, buf, count); }
static ssize_t (*real_read)(int, void *, size_t) = libc_read;
static int io_calls, io_eintr_left, io_fail, io_fail_errno, seen_pread, seen_n;
static size_t io_partial;
static off_t seen_off[8];
static int peek_byte(int fd)
{
    off_t was = lseek(fd, 0, SEEK_CUR);
    char byte = 0;
    if (lseek(fd, 0, SEEK_SET) < 0) return -1;
    ssize_t n = real_read(fd, &byte, 1);
    int saved = errno;
    if (was >= 0) lseek(fd, was, SEEK_SET);
    errno = saved;
    return n == 1 ? (unsigned char)byte : -1;
}
static ssize_t io_intercept(int fd, void *buf, size_t count, off_t offset, int use_off)
{
    int yielded = !machine_held;
    if (yielded) {
        saw_unheld = 1;
        if (require_alive) {
            CHECK(heap && heap->alive && refs >= 1);
            CHECK(heap_fd_closes == 0);
            CHECK(peek_byte(fd) == 'A');
            require_alive = 0;
        }
    }
    if (use_off) {
        seen_pread = 1;
        if (seen_n < 8) seen_off[seen_n++] = offset;
    }
    ++io_calls;
    if (yielded && io_eintr_left > 0) { --io_eintr_left; errno = EINTR; return -1; }
    if (yielded && io_fail) { io_fail = 0; errno = io_fail_errno; return -1; }
    if (yielded && io_partial && count > io_partial) count = io_partial;
    if (!use_off) return real_read(fd, buf, count);
    off_t was = lseek(fd, 0, SEEK_CUR);
    if (lseek(fd, offset, SEEK_SET) < 0) return -1;
    ssize_t got = real_read(fd, buf, count);
    int saved = errno;
    if (was >= 0) lseek(fd, was, SEEK_SET);
    errno = saved;
    return got;
}
static ssize_t yield_read(int fd, void *buf, size_t count)
{
    return io_intercept(fd, buf, count, 0, 0);
}
static ssize_t yield_pread(int fd, void *buf, size_t count, off_t offset)
{
    return io_intercept(fd, buf, count, offset, 1);
}
#define read yield_read
#define pread yield_pread
static void *watcher(void *arg)
{
    (void)arg;
    while (!__atomic_load_n(&watch_stop, __ATOMIC_ACQUIRE)) {
        if (__atomic_load_n(&in_yield, __ATOMIC_ACQUIRE) && !machine_held) {
            __atomic_store_n(&saw_unheld, 1, __ATOMIC_RELEASE);
            return NULL;
        }
        sched_yield();
    }
    return NULL;
}
'''

FILE_TAIL = r'''
static void setup_stack(uint32_t handle, uint32_t buffer, uint32_t size, uint32_t written)
{
    g_esp = 256;
    ARG(0) = handle;
    ARG(1) = buffer;
    ARG(2) = size;
    ARG(3) = written;
    ARG(4) = 0;
}
static void write_bytes(const char *path, const char *bytes)
{
    int fd = open(path, O_CREAT | O_TRUNC | O_RDWR, 0664);
    CHECK(fd >= 0);
    CHECK(write(fd, bytes, strlen(bytes)) == (ssize_t)strlen(bytes));
    close(fd);
}
static void reset_io(void)
{
    io_calls = io_eintr_left = io_fail = seen_pread = seen_n = guest_unheld = 0;
    io_partial = 0;
    close_during_yield = require_alive = 0;
    scramble_at = 0;
    decoy_fd = recycled_fd = -1;
    decoy_path[0] = 0;
    heap_fd_closes = destroy_count = 0;
    expect_pin = 0;
}
static void fill_file(const char *path, size_t n, char byte, char head)
{
    int fd = open(path, O_CREAT | O_TRUNC | O_RDWR, 0664);
    CHECK(fd >= 0);
    char *buf = (char *)malloc(n);
    CHECK(buf);
    memset(buf, byte, n);
    if (head) buf[0] = head;
    CHECK(write(fd, buf, n) == (ssize_t)n);
    free(buf);
    close(fd);
}
static void hold_file(int fd, int shared, int64_t pos)
{
    if (dead) { free(dead); dead = NULL; }
    heap = (file_t *)calloc(1, sizeof *heap);
    CHECK(heap);
    heap->fd = fd;
    heap->shared = shared;
    heap->alive = 1;
    heap->pos = pos;
    refs = 1;
}
static void setup_read(uint32_t size, uint32_t overlapped)
{
    g_esp = 256;
    ARG(0) = 1;
    ARG(1) = 8192;
    ARG(2) = size;
    ARG(3) = 64;
    ARG(4) = overlapped;
    MEM32(64) = 0xffffffffu;
    if (overlapped) {
        MEM32(overlapped) = 0x11111111u;
        MEM32(overlapped + 4) = 0x22222222u;
    }
    memset(guest + 8192, 0x3f, size ? size : 1);
    guest_unheld = 0;
}
static void release_held(int fd, int shared)
{
    if (heap_fd_closes == 0 && fd >= 0 && !shared) close(fd);
    if (shared && fd >= 0) close(fd);
    if (decoy_fd >= 0) { close(decoy_fd); decoy_fd = -1; }
    if (recycled_fd >= 0) { close(recycled_fd); recycled_fd = -1; }
    if (heap) { free(heap); heap = NULL; }
    if (dead) { free(dead); dead = NULL; }
    refs = 1;
    expect_pin = 0;
}
static void read_lifetime(const char *dir)
{
    const uint32_t large = 65536;
    char original[512], decoy[512];
    snprintf(original, sizeof original, "%s/read-original.bin", dir);
    snprintf(decoy, sizeof decoy, "%s/read-decoy.bin", dir);
    fill_file(original, 80000, 'O', 'A');
    fill_file(decoy, 80000, 'D', 0);
    int yields_before, fd;

    heap = NULL;
    refs = 1;
    live.std_stream = 1;
    live.is_dir = 0;
    live.fd = -1;
    reset_io();
    setup_read(4, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 1 && yields == yields_before && MEM32(64) == 0 && guest_unheld == 0);
    live.std_stream = 0;
    live.is_dir = 1;
    setup_read(4, 0);
    CHECK(ReadFile_impl() == 0 && last_error == ERROR_INVALID_HANDLE_ && yields == yields_before);
    live.is_dir = 0;
    setup_read(4, 0);
    ARG(0) = 99;
    CHECK(ReadFile_impl() == 0 && last_error == ERROR_INVALID_HANDLE_);
    vm_ok = 0;
    setup_read(4, 0);
    CHECK(ReadFile_impl() == 0 && last_error == 998u && yields == yields_before);
    vm_ok = 1;

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 0, 0);
    reset_io();
    setup_read(0, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 1 && yields == yields_before && io_calls == 0 && MEM32(64) == 0 && refs == 1);
    reset_io();
    setup_read(4, 0);
    CHECK(ReadFile_impl() == 1 && yields == yields_before && io_calls == 1 && !seen_pread && refs == 1);
    CHECK(guest[8192] == 'A' && guest_unheld == 0);
    CHECK(lseek(fd, 0, SEEK_CUR) == 4);
    release_held(fd, 0);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 3);
    reset_io();
    setup_read(4, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 1 && yields == yields_before && seen_pread && seen_off[0] == 3 && heap->pos == 7);
    CHECK(lseek(fd, 0, SEEK_CUR) == 0 && refs == 1 && guest[8192] == 'O');
    reset_io();
    setup_read(0, 384);
    MEM32(384 + 8) = 0;
    MEM32(384 + 12) = 0;
    CHECK(ReadFile_impl() == 1 && yields == yields_before && io_calls == 1 && MEM32(64) == 0);
    release_held(fd, 1);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 0, 41);
    reset_io();
    io_partial = 100;
    expect_pin = 1;
    require_alive = 1;
    setup_read(large, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 1 && yields == yields_before + 1 && guest_unheld == 0 && refs == 1);
    CHECK(MEM32(64) == large && guest[8192] == 'A' && guest[8193] == 'O' && guest[8192 + large - 1] == 'O');
    CHECK(lseek(fd, 0, SEEK_CUR) == (off_t)large && heap->pos == 41 && io_calls > 4);
    release_held(fd, 0);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    if (lseek(fd, 0, SEEK_END) > 100) CHECK(ftruncate(fd, 100) == 0);
    CHECK(lseek(fd, 0, SEEK_SET) == 0);
    hold_file(fd, 0, 0);
    reset_io();
    expect_pin = 1;
    setup_read(large, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 1 && yields == yields_before + 1 && MEM32(64) == 100 && guest[8192] == 'A');
    release_held(fd, 0);
    fill_file(original, 80000, 'O', 'A');

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 5);
    reset_io();
    io_fail = 1;
    io_fail_errno = EBADF;
    expect_pin = 1;
    setup_read(large, 0);
    yields_before = yields;
    CHECK(ReadFile_impl() == 0 && last_error == ERROR_INVALID_HANDLE_ && yields == yields_before + 1);
    CHECK(g_esp == 256 && heap->pos == 5 && refs == 1 && guest_unheld == 0);
    reset_io();
    io_eintr_left = 1;
    io_partial = 16384;
    expect_pin = 1;
    require_alive = 1;
    setup_read(large, 0);
    CHECK(ReadFile_impl() == 1 && MEM32(64) == large && seen_off[0] == 5 && seen_off[1] == 5);
    CHECK(heap->pos == 5 + (int64_t)large && lseek(fd, 0, SEEK_CUR) == 0);
    release_held(fd, 1);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 0, 0);
    reset_io();
    io_eintr_left = 1;
    expect_pin = 1;
    setup_read(large, 384);
    MEM32(384 + 8) = 8;
    MEM32(384 + 12) = 0;
    yields_before = yields;
    CHECK(ReadFile_impl() == 0 && yields == yields_before + 1 && io_calls == 1 && refs == 1);
    CHECK(MEM32(384) == 0x11111111u && heap->pos == 0);
    reset_io();
    expect_pin = 1;
    setup_read(large, 384);
    MEM32(384 + 8) = 3;
    MEM32(384 + 12) = 1;
    CHECK(ReadFile_impl() == 1 && MEM32(64) == 0 && seen_off[0] == (off_t)(((uint64_t)1 << 32) | 3));
    release_held(fd, 0);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 1);
    reset_io();
    scramble_at = 384 + 8;
    setup_read(large, 384);
    MEM32(384 + 8) = 8;
    MEM32(384 + 12) = 0;
    CHECK(ReadFile_before() == 1 && guest[8192] == 'A' && guest_unheld == 1 && heap->pos == (int64_t)large);
    release_held(fd, 1);
    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 1);
    reset_io();
    scramble_at = 384 + 8;
    expect_pin = 1;
    setup_read(large, 384);
    MEM32(384 + 8) = 8;
    MEM32(384 + 12) = 0;
    CHECK(ReadFile_impl() == 1 && guest[8192] == 'O' && guest_unheld == 0);
    CHECK(heap->pos == 8 + (int64_t)large && MEM32(384) == 0 && MEM32(384 + 4) == large && refs == 1);
    release_held(fd, 1);

    snprintf(decoy_path, sizeof decoy_path, "%s", decoy);
    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 0, 0);
    reset_io();
    snprintf(decoy_path, sizeof decoy_path, "%s", decoy);
    close_during_yield = 1;
    setup_read(large, 0);
    CHECK(ReadFile_before() == 1 && guest[8192] == 'D' && destroy_count == 1 && heap_fd_closes == 1);
    printf("old read recycled fd byte=%c\n", guest[8192]);
    release_held(fd, 0);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 0, 0);
    reset_io();
    snprintf(decoy_path, sizeof decoy_path, "%s", decoy);
    close_during_yield = 1;
    expect_pin = 1;
    require_alive = 1;
    setup_read(large, 0);
    CHECK(ReadFile_impl() == 1 && guest[8192] == 'A' && guest_unheld == 0);
    CHECK(destroy_count == 1 && heap_fd_closes == 1 && refs == 0 && g_esp == 256);
    release_held(fd, 0);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 4);
    reset_io();
    decoy_fd = open(decoy, O_RDONLY);
    CHECK(decoy_fd >= 0 && decoy_fd != fd);
    close_during_yield = 1;
    setup_read(large, 0);
    CHECK(ReadFile_before() == 1 && guest[8192] == 'D' && heap_fd_closes == 0 && destroy_count == 1);
    CHECK(peek_byte(fd) == 'A');
    release_held(fd, 1);

    fd = open(original, O_RDWR);
    CHECK(fd >= 0);
    hold_file(fd, 1, 4);
    reset_io();
    decoy_fd = open(decoy, O_RDONLY);
    CHECK(decoy_fd >= 0 && decoy_fd != fd);
    close_during_yield = 1;
    expect_pin = 1;
    require_alive = 1;
    io_partial = 32768;
    setup_read(large, 0);
    CHECK(ReadFile_impl() == 1 && guest[8192] == 'O' && guest_unheld == 0 && seen_off[0] == 4);
    CHECK(heap == NULL && dead && dead->pos == 4 + (int64_t)large && heap_fd_closes == 0 && destroy_count == 1);
    CHECK(peek_byte(fd) == 'A' && refs == 0);
    release_held(fd, 1);
    printf("PASS read lifetime\n");
}
int main(int argc, char **argv)
{
    CHECK(argc == 2);
    const char *dir = argv[1];
    char path[512], path2[512], map[512];
    snprintf(path, sizeof path, "%s/note.txt", dir);
    snprintf(path2, sizeof path2, "%s/other.txt", dir);
    pthread_t watch;
    CHECK(!pthread_create(&watch, NULL, watcher, NULL));

    write_bytes(path, "abcdefgh");
    live.fd = open(path, O_RDWR);
    CHECK(live.fd >= 0);
    CHECK(lseek(live.fd, 3, SEEK_SET) == 3);
    refs = 1;
    expect_pin = 0;
    setup_stack(1, 0, 0, 0);
    int yields_before = yields;
    CHECK(set_end_before() == 1);
    CHECK(yields == yields_before && trunc_held == 1 && trunc_unheld == 0);
    struct stat st;
    CHECK(!fstat(live.fd, &st) && st.st_size == 3);
    close(live.fd);

    write_bytes(path, "abcdefgh");
    live.fd = open(path, O_RDWR);
    CHECK(lseek(live.fd, 3, SEEK_SET) == 3);
    refs = 1;
    expect_pin = 1;
    int unheld_before = trunc_unheld;
    CHECK(set_end_of_file(1) == 1);
    expect_pin = 0;
    CHECK(trunc_unheld == unheld_before + 1 && refs == 1);
    CHECK(!fstat(live.fd, &st) && st.st_size == 3);
    CHECK(last_error == 0 || set_end_of_file(99) == 0);
    CHECK(set_end_of_file(99) == 0 && last_error == ERROR_INVALID_HANDLE_);
    live.shared = 1;
    CHECK(set_end_of_file(1) == 0 && last_error == ERROR_ACCESS_DENIED_);
    live.shared = 0;
    close(live.fd);

    write_bytes(path2, "zzzz");
    refs = 1;
    live.fd = open(path2, O_RDWR);
    CHECK(live.fd >= 0);
    memset(guest + 1024, 0x5a, 4);
    setup_stack(1, 1024, 4, 512);
    expect_pin = 0;
    yields_before = yields;
    CHECK(WriteFile_before() == 1);
    CHECK(yields == yields_before && MEM32(512) == 4);
    expect_pin = 1;
    setup_stack(1, 1024, 4, 512);
    memset(guest + 1024, 0x31, 4);
    yields_before = yields;
    int refresh_before = view_refreshes;
    CHECK(WriteFile_impl() == 1);
    CHECK(view_refreshes == refresh_before + 1);
    CHECK(yields == yields_before + 1 && MEM32(512) == 4 && refs == 1);
    CHECK(lseek(live.fd, 0, SEEK_SET) == 0);
    char got[8] = {0};
    CHECK(read(live.fd, got, 8) >= 4);
    CHECK(got[0] == 0x5a && got[4] == 0x31);
    setup_stack(1, 1024, 0, 512);
    yields_before = yields;
    CHECK(WriteFile_impl() == 1 && yields == yields_before && MEM32(512) == 0);
    CHECK(view_refreshes == refresh_before + 1);
    expect_pin = 0;
    close(live.fd);

    int changed = files_changed;
    CHECK(delete_file_before(path) == 1 && files_changed == changed + 1 && unlink_held >= 1);
    CHECK(stat(path, &st) != 0);
    write_bytes(path, "q");
    changed = files_changed;
    int unheld_un = unlink_unheld;
    CHECK(delete_file(path) == 1 && files_changed == changed + 1 && unlink_unheld == unheld_un + 1);
    CHECK(stat(path, &st) != 0);
    CHECK(delete_file(path) == 0 && last_error == ERROR_FILE_NOT_FOUND_);

    snprintf(map, sizeof map, "%s/map-XXXXXX", dir);
    int stage = -1;
    int unlinked_maps = unlink_unheld;
    int truncated_maps = trunc_unheld;
    yields_before = yields;
    int fd = mapping_temp_open(map, 4096, &stage);
    CHECK(fd >= 0 && stage == 0);
    CHECK(yields == yields_before + 1);
    CHECK(unlink_unheld == unlinked_maps + 1 && trunc_unheld == truncated_maps + 1);
    CHECK(!fstat(fd, &st) && st.st_size == 4096);
    close(fd);
    real_unlink(map);
    snprintf(map, sizeof map, "%s/zero-XXXXXX", dir);
    CHECK(mapping_temp_open(map, 0, &stage) < 0 && stage == 0);
    if (!strchr(map, 'X')) real_unlink(map);

    write_bytes(path, "gone");
    int doomed = open(path, O_RDWR);
    CHECK(doomed >= 0);
    file_t dying;
    memset(&dying, 0, sizeof dying);
    dying.fd = doomed;
    dying.delete_on_close = 1;
    dying.host_path = strdup(path);
    void_object obj;
    obj.data = &dying;
    int held_un = unlink_held;
    yields_before = yields;
    int changed_destroy = files_changed;
    file_destroy_before(&obj);
    CHECK(yields == yields_before && unlink_held == held_un + 1 && files_changed == changed_destroy + 1);
    CHECK(stat(path, &st) != 0);

    write_bytes(path, "gone");
    doomed = open(path, O_RDWR);
    CHECK(doomed >= 0);
    memset(&dying, 0, sizeof dying);
    dying.fd = doomed;
    dying.delete_on_close = 1;
    dying.host_path = strdup(path);
    obj.data = &dying;
    int unheld_un2 = unlink_unheld;
    yields_before = yields;
    changed_destroy = files_changed;
    file_destroy(&obj);
    CHECK(yields == yields_before + 1 && unlink_unheld == unheld_un2 + 1);
    CHECK(files_changed == changed_destroy + 1 && stat(path, &st) != 0);
    read_lifetime(dir);
    CHECK(saw_unheld == 1 && g_esp != 0);
    __atomic_store_n(&watch_stop, 1, __ATOMIC_RELEASE);
    CHECK(!pthread_join(watch, NULL));
    printf("PASS file yield\n");
    return 0;
}
'''

HANDOFF_GLOBALS = r'''
static machine_waiter *machine_waiters;
static pthread_mutex_t cs_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cs_cond = PTHREAD_COND_INITIALIZER;
static uint64_t cs_generation;
static uint32_t cs_waiters;
static uint32_t cs_legacy_waiters;
static cs_waiter *cs_waiter_list;
'''

HANDOFF_FUNCS = (
    "static int legacy_wake(void)",
    "static void machine_wake_turn_locked(void)",
    "static void machine_wait_turn_locked(uint64_t ticket)",
    "static uint64_t now_ns(void)",
    "static void machine_acquire(void)",
    "static void machine_release(void)",
    "static int machine_contended(void)",
    "static void own_machine(void_thread *t)",
    "void void_blocking_begin(void)",
    "void void_blocking_end(void)",
    "static void cs_enter(uint32_t cs)",
    "static void cs_leave(uint32_t cs)",
    "static void yield_hook(void)",
)

GUEST_TOKENS = ("GPTR", "MEM32", "g_eax", "g_esp", "ARG(")


def forbid_guest(name, body):
    for token in GUEST_TOKENS:
        if token in body:
            raise SystemExit(f"{name} refers to guest state ({token})")


def wrap_body(name, body):
    return f"static uint32_t {name}(void)\n{body}\n"


def build_handoff(source):
    parts = [HANDOFF_HEAD, typedef(source, "machine_waiter"), typedef(source, "cs_waiter"), HANDOFF_GLOBALS]
    parts.extend(extract(source, signature) for signature in HANDOFF_FUNCS)
    parts.append(HANDOFF_TAIL)
    return "\n".join(parts)


def build_old_machine(before):
    parts = [
        HANDOFF_HEAD,
        extract(before, "static uint64_t now_ns(void)"),
        extract(before, "static void machine_acquire(void)"),
        extract(before, "static void machine_release(void)"),
        OLD_TAIL,
    ]
    return "\n".join(parts)


def build_files(current, before):
    destroy_before = extract(before, "static void file_destroy(void_object *o)").replace(
        "file_destroy", "file_destroy_before", 1)
    delete_before = extract(before, "static uint32_t delete_file(const char *path)").replace(
        "delete_file", "delete_file_before", 1)
    parts = [
        FILE_HEAD,
        extract(current, "uint32_t void_errno_to_win32(int e)"),
        extract(current, "static int host_ftruncate(int fd, off_t length, int *err)"),
        extract(current, "static int host_unlink(const char *path, int *err)"),
        destroy_before,
        delete_before,
        wrap_body("set_end_before", export_body(before, "SetEndOfFile")),
        wrap_body("WriteFile_before", export_body(before, "WriteFile")),
        extract(current, "static void file_destroy(void_object *o)"),
        extract(current, "static uint32_t delete_file(const char *path)"),
        extract(current, "static off_t host_lseek(file_t *f, uint32_t h, off_t distance, int whence)"),
        extract(current, "static uint32_t set_end_of_file(uint32_t h)"),
        extract(current, "static int mapping_temp_open(char *path, uint64_t size, int *stage)"),
        wrap_body("WriteFile_impl", export_body(current, "WriteFile")),
        wrap_body("ReadFile_before", export_body(before, "ReadFile")),
        wrap_body("ReadFile_impl", export_body(current, "ReadFile")),
        FILE_TAIL,
    ]
    return "\n".join(parts)


def compile_host(zig, source_path, exe_path):
    command = [
        zig, "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O2", "-Wall", "-Werror",
        "-Wno-unused-function", "-pthread", str(source_path), "-o", str(exe_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"compile failed: {source_path.name}\n{result.stderr}")


def run_probe(exe, args):
    result = subprocess.run([str(exe), *args], capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode != 0:
        raise SystemExit(f"{exe.name} exited {result.returncode}")
    return result.stdout


def android_compile(source, out_obj, define):
    command = [
        str(CLANG), "--target=aarch64-linux-android26", "-fno-strict-aliasing", "-fwrapv",
        "-fvisibility=hidden", "-fPIC", "-ffp-contract=off", "-fno-math-errno", "-O2", "-std=gnu11",
        "-Wall", "-Wno-unused-function", "-Wno-unused-variable", "-DRECOMP_TRACE",
        "-I" + str(ROOT / "android/runtime"), "-I" + str(ROOT / "android/host"),
        "-c", str(source), "-o", str(out_obj),
    ]
    if define:
        command.append(define)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"android compile failed: {out_obj.name}\n{result.stderr}")
    if result.stderr.strip():
        print(result.stderr.strip())


def main():
    threads = THREADS.read_text(encoding="utf-8")
    files = FILES.read_text(encoding="utf-8")
    before_threads = (BEFORE / "threads.c").read_text(encoding="utf-8")
    before_files = (BEFORE / "files.c").read_text(encoding="utf-8")
    for signature in UNCHANGED:
        if extract(threads, signature) != extract(before_threads, signature):
            raise SystemExit("production function changed: " + signature)
    print("unchanged scheduling functions match runtime-before")
    for name, signature in (
        ("host_ftruncate", "static int host_ftruncate(int fd, off_t length, int *err)"),
        ("host_unlink", "static int host_unlink(const char *path, int *err)"),
        ("mapping_temp_open", "static int mapping_temp_open(char *path, uint64_t size, int *stage)"),
        ("set_end_of_file", "static uint32_t set_end_of_file(uint32_t h)"),
        ("delete_file", "static uint32_t delete_file(const char *path)"),
    ):
        forbid_guest(name, extract(files, signature))
    write_body = export_body(files, "WriteFile")
    try:
        yielded = write_body.split("void_blocking_begin()", 1)[1].split("void_blocking_end()", 1)[0]
    except IndexError:
        raise SystemExit("WriteFile does not yield")
    forbid_guest("WriteFile yield", yielded)
    read_body = export_body(files, "ReadFile")
    if "size >= 65536" not in read_body:
        raise SystemExit("ReadFile yield threshold changed")
    try:
        read_yield = read_body.split("void_blocking_begin()", 1)[1].split("void_blocking_end()", 1)[0]
    except IndexError:
        raise SystemExit("ReadFile does not yield")
    forbid_guest("ReadFile yield", read_yield)
    if "f->" in read_yield:
        raise SystemExit("ReadFile yield still uses the file object")
    for needle in ("0x10E4B2C6", "0x10AC9850", "10AC9850"):
        if needle in threads or needle in files:
            raise SystemExit("copied game address " + needle)

    zig = shutil.which("zig")
    if not zig:
        raise SystemExit("zig is not on PATH")
    if not CLANG.is_file():
        raise SystemExit("NDK clang is missing")
    OUT.mkdir(parents=True, exist_ok=True)
    handoff_c = OUT / "handoff.c"
    old_c = OUT / "before_machine.c"
    files_c = OUT / "file_yield.c"
    handoff_c.write_text(build_handoff(threads), encoding="utf-8")
    old_c.write_text(build_old_machine(before_threads), encoding="utf-8")
    files_c.write_text(build_files(files, before_files), encoding="utf-8")
    compile_host(zig, handoff_c, OUT / "handoff.exe")
    compile_host(zig, old_c, OUT / "before_machine.exe")
    compile_host(zig, files_c, OUT / "file_yield.exe")
    run_probe(OUT / "handoff.exe", [])
    run_probe(OUT / "before_machine.exe", [])
    work = OUT / "io"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    read_out = run_probe(OUT / "file_yield.exe", [str(work)])
    if "PASS read lifetime" not in read_out or "old read recycled fd byte=D" not in read_out:
        raise SystemExit("read lifetime probe did not show the old body using the recycled fd")
    for edition, define in (("2009", None), ("2008", "-DVOID_RELEASE")):
        android_compile(THREADS, OUT / f"threads-{edition}.o", define)
        android_compile(FILES, OUT / f"files-{edition}.o", define)
        print(f"android api26 {edition} threads.c files.c compiled")
    print("PASS test_runtime_handoff")


if __name__ == "__main__":
    main()
