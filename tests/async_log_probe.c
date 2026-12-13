/* Runs the production session logger (android/host/core.c) on the host.
 * The Android API 26 link of this file is a compile check; behaviour runs here. */
#define _GNU_SOURCE
#include "../android/host/core.c"

#include <fcntl.h>
#include <sys/stat.h>
#include <sys/wait.h>

#ifndef F_GETPIPE_SZ
#define F_GETPIPE_SZ 1032
#endif

const recomp_dispatch_entry_t recomp_dispatch_table[1] = {{0, 0}};
const uint32_t recomp_dispatch_count = 0;
VOID_HIDDEN recomp_ehframe_t *g_eh_frames;
VOID_HIDDEN uint32_t g_eh_obj, g_eh_info;
int void_vm_readable(uint32_t address, uint32_t size)
{
    (void)address;
    (void)size;
    return 0;
}

static _Atomic int host_inits;
void void_host_thread_init(void)
{
    atomic_fetch_add_explicit(&host_inits, 1, memory_order_relaxed);
}

static void quiet(void)
{
    FILE *null = freopen("/dev/null", "w", stderr);
    if (!null) perror("stderr");
}

static char *read_file(const char *path, size_t *length)
{
    FILE *file = fopen(path, "rb");
    char *data;
    long size;
    if (!file) return NULL;
    if (fseek(file, 0, SEEK_END) != 0 || (size = ftell(file)) < 0 || fseek(file, 0, SEEK_SET) != 0) {
        fclose(file);
        return NULL;
    }
    data = (char *)malloc((size_t)size + 1);
    if (!data) { fclose(file); return NULL; }
    if (size && fread(data, (size_t)size, 1, file) != 1) { free(data); fclose(file); return NULL; }
    data[size] = 0;
    fclose(file);
    *length = (size_t)size;
    return data;
}

static int spawn(void (*fn)(void))
{
    pid_t pid;
    int status;
    fflush(stdout);
    pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        quiet();
        fn();
        exit(0);
    }
    if (waitpid(pid, &status, 0) < 0) return -1;
    return status;
}

static void expect_exit(const char *name, void (*fn)(void), int code)
{
    int status = spawn(fn);
    if (!WIFEXITED(status) || WEXITSTATUS(status) != code) {
        printf("FAIL %s exit status 0x%x (wanted %d)\n", name, status, code);
        exit(1);
    }
    printf("PASS %s\n", name);
}

static void expect_signal(const char *name, void (*fn)(void), int signo)
{
    int status = spawn(fn);
    if (!WIFSIGNALED(status) || WTERMSIG(status) != signo) {
        printf("FAIL %s status 0x%x (wanted signal %d)\n", name, status, signo);
        exit(1);
    }
    printf("PASS %s\n", name);
}

/* ----------------------------------------------------------- concurrency */

#define PRODUCERS 4
#define LINES_EACH 1000

typedef struct { int id; } prod_arg;

static void *producer(void *arg)
{
    prod_arg *prod = (prod_arg *)arg;
    for (int i = 0; i < LINES_EACH; ++i) void_log("P%02d %04d", prod->id, i);
    return NULL;
}

static void test_order(void)
{
    prod_arg args[PRODUCERS];
    pthread_t threads[PRODUCERS];
    int next[PRODUCERS] = {0};
    size_t length = 0;
    char *data;
    char *cursor;
    void_log_open("/tmp/void-async-log/order.txt");
    for (int i = 0; i < PRODUCERS; ++i) {
        args[i].id = i;
        if (pthread_create(&threads[i], NULL, producer, &args[i]) != 0) exit(1);
    }
    for (int i = 0; i < PRODUCERS; ++i) pthread_join(threads[i], NULL);
    void_log_flush();
    if (atomic_load_explicit(&host_inits, memory_order_relaxed) < 1) {
        printf("writer did not call void_host_thread_init\n");
        exit(1);
    }
    data = read_file("/tmp/void-async-log/order.txt", &length);
    if (!data) exit(1);
    cursor = data;
    while (cursor < data + length) {
        int id, seq, matched;
        char *nl = memchr(cursor, '\n', (size_t)(data + length - cursor));
        if (!nl) { printf("order: truncated line\n"); exit(1); }
        *nl = 0;
        matched = sscanf(cursor, "P%02d %04d", &id, &seq);
        if (matched != 2 || id < 0 || id >= PRODUCERS || seq != next[id]) {
            printf("order: bad line '%s'\n", cursor);
            exit(1);
        }
        next[id]++;
        cursor = nl + 1;
    }
    for (int i = 0; i < PRODUCERS; ++i) if (next[i] != LINES_EACH) exit(1);
    free(data);
}

static void test_reopen(void)
{
    size_t length = 0;
    char *data;
    void_log_open("/tmp/void-async-log/reopen-a.txt");
    for (int i = 0; i < LINES_EACH; ++i) void_log("A %04d", i);
    void_log_open("/tmp/void-async-log/reopen-b.txt");
    for (int i = 0; i < LINES_EACH; ++i) void_log("B %04d", i);
    void_log_flush();
    data = read_file("/tmp/void-async-log/reopen-a.txt", &length);
    if (!data) exit(1);
    for (int i = 0; i < LINES_EACH; ++i) {
        char line[32];
        int n = snprintf(line, sizeof line, "A %04d\n", i);
        if (n < 0 || (size_t)n > length || memcmp(data, line, (size_t)n) != 0) {
            printf("reopen A missing %d\n", i);
            exit(1);
        }
        data += n;
        length -= (size_t)n;
    }
    if (length != 0) { printf("reopen A trailing %zu\n", length); exit(1); }
    data = read_file("/tmp/void-async-log/reopen-b.txt", &length);
    if (!data) exit(1);
    for (int i = 0; i < LINES_EACH; ++i) {
        char line[32];
        int n = snprintf(line, sizeof line, "B %04d\n", i);
        if (n < 0 || (size_t)n > length || memcmp(data, line, (size_t)n) != 0) exit(1);
        data += n;
        length -= (size_t)n;
    }
    if (length != 0) exit(1);
}

static void test_startup(void)
{
    size_t length = 0;
    char *data;
    setenv("VOID_LOG_WRITER_FAIL", "1", 1);
    void_log_open("/tmp/void-async-log/startup.txt");
    for (int i = 0; i < LINES_EACH; ++i) void_log("U %04d", i);
    /* The failed writer must have written these on the caller, before flush. */
    data = read_file("/tmp/void-async-log/startup.txt", &length);
    if (!data || length == 0) { printf("startup: file empty before flush\n"); exit(1); }
    free(data);
    void_log_flush();
    if (atomic_load_explicit(&host_inits, memory_order_relaxed) != 0) {
        printf("startup: writer thread ran\n");
        exit(1);
    }
    data = read_file("/tmp/void-async-log/startup.txt", &length);
    if (!data) exit(1);
    for (int i = 0; i < LINES_EACH; ++i) {
        char line[32];
        int n = snprintf(line, sizeof line, "U %04d\n", i);
        if (n < 0 || (size_t)n > length || memcmp(data, line, (size_t)n) != 0) exit(1);
        data += n;
        length -= (size_t)n;
    }
    if (length != 0) exit(1);
}

static void test_fatal(void)
{
    void_log_open("/tmp/void-async-log/fatal.txt");
    for (int i = 0; i < 1000; ++i) void_log("F %04d", i);
    void_fatal("marker-fatal");
}

static void test_signal(void)
{
    setenv("PORT_CRASH_JOURNAL", "/tmp/void-async-log/journal", 1);
    void_log_open("/tmp/void-async-log/signal.txt");
    for (int i = 0; i < 1000; ++i) void_log("G %04d", i);
    void_install_fault_handlers();
    g_eax = 0x13579bdfu;
    g_enter_idx = 1;
    g_enter_trace[0] = 0x11001234u;
    g_icall_trace_idx = 1;
    g_icall_from[0] = 0x11005678u;
    g_icall_trace[0] = 0xf0000080u;
    alarm(10);
    pthread_mutex_lock(&log_lock);
    raise(SIGABRT);
    printf("signal: handler returned\n");
    exit(1);
}

/* --------------------------------------------------------------- slow I/O */

typedef struct {
    const char *path;
    pthread_mutex_t mu;
    pthread_cond_t cv;
    int opened;
    int go;
    int cap;
    char *data;
    size_t length;
    int error;
} fifo_reader;

static void *read_after_sleep(void *arg)
{
    fifo_reader *reader = (fifo_reader *)arg;
    struct timespec delay = { 0, 500000000 };
    int fd = open(reader->path, O_RDONLY);
    char buf[4096];
    if (fd < 0) { reader->error = errno; return NULL; }
    reader->cap = fcntl(fd, F_GETPIPE_SZ);
    if (reader->cap <= 0) reader->cap = 65536;
    pthread_mutex_lock(&reader->mu);
    reader->opened = 1;
    pthread_cond_signal(&reader->cv);
    pthread_mutex_unlock(&reader->mu);
    nanosleep(&delay, NULL);
    for (;;) {
        ssize_t n = read(fd, buf, sizeof buf);
        if (n < 0) { if (errno == EINTR) continue; reader->error = errno; break; }
        if (n == 0) break;
        reader->data = (char *)realloc(reader->data, reader->length + (size_t)n + 1);
        memcpy(reader->data + reader->length, buf, (size_t)n);
        reader->length += (size_t)n;
    }
    close(fd);
    return NULL;
}

static void *read_when_released(void *arg)
{
    fifo_reader *reader = (fifo_reader *)arg;
    int fd = open(reader->path, O_RDONLY);
    char buf[8192];
    if (fd < 0) { reader->error = errno; return NULL; }
    reader->cap = fcntl(fd, F_GETPIPE_SZ);
    if (reader->cap <= 0) reader->cap = 65536;
    pthread_mutex_lock(&reader->mu);
    reader->opened = 1;
    pthread_cond_signal(&reader->cv);
    while (!reader->go) pthread_cond_wait(&reader->cv, &reader->mu);
    pthread_mutex_unlock(&reader->mu);
    for (;;) {
        ssize_t n = read(fd, buf, sizeof buf);
        if (n < 0) { if (errno == EINTR) continue; reader->error = errno; break; }
        if (n == 0) break;
        reader->data = (char *)realloc(reader->data, reader->length + (size_t)n + 1);
        memcpy(reader->data + reader->length, buf, (size_t)n);
        reader->length += (size_t)n;
    }
    close(fd);
    return NULL;
}

static void wait_open(fifo_reader *reader)
{
    pthread_mutex_lock(&reader->mu);
    while (!reader->opened && !reader->error) pthread_cond_wait(&reader->cv, &reader->mu);
    pthread_mutex_unlock(&reader->mu);
    if (reader->error) exit(1);
}

static void fifo_init(fifo_reader *reader, const char *path)
{
    memset(reader, 0, sizeof *reader);
    reader->path = path;
    pthread_mutex_init(&reader->mu, NULL);
    pthread_cond_init(&reader->cv, NULL);
    unlink(path);
    if (mkfifo(path, 0600) != 0) {
        printf("mkfifo %s: %s\n", path, strerror(errno));
        exit(1);
    }
}

static double mono(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void test_slow(void)
{
    fifo_reader reader;
    pthread_t thread;
    double start, elapsed;
    int count, line_len;
    char sample[64];
    char *expect;
    size_t filled = 0;
    line_len = snprintf(sample, sizeof sample, "S %06d\n", 0);
    fifo_init(&reader, "/tmp/void-async-log/slow.fifo");
    if (pthread_create(&thread, NULL, read_after_sleep, &reader) != 0) exit(1);
    void_log_open(reader.path);
    wait_open(&reader);
    if (reader.cap > (1 << 20)) { printf("pipe cap %d is too large for this probe\n", reader.cap); exit(1); }
    count = reader.cap / line_len + 128;
    expect = (char *)malloc((size_t)count * (size_t)line_len + 1);
    if (!expect) exit(1);
    start = mono();
    for (int i = 0; i < count; ++i) {
        int n = snprintf(expect + filled, (size_t)line_len + 1, "S %06d\n", i);
        if (n != line_len) exit(1);
        filled += (size_t)n;
        void_log("S %06d", i);
    }
    elapsed = mono() - start;
    /* The reader is still asleep. Async copies into the ring and returns.
     * Sync writes the pipe on this thread and cannot finish before the reader. */
    if (getenv("VOID_LOG_SYNC") && getenv("VOID_LOG_SYNC")[0] && strcmp(getenv("VOID_LOG_SYNC"), "0") != 0) {
        if (elapsed < 0.35) { printf("sync elapsed %.3f s, expected the blocking path\n", elapsed); exit(1); }
    } else if (elapsed > 0.20) {
        printf("async elapsed %.3f s while the reader was asleep\n", elapsed);
        exit(1);
    }
    printf("slow elapsed %.3f s lines %d pipe %d\n", elapsed, count, reader.cap);
    void_log_flush();
    void_log_open(NULL);
    pthread_join(thread, NULL);
    if (reader.error || reader.length != filled || memcmp(reader.data, expect, filled) != 0) {
        printf("slow content %zu wanted %zu\n", reader.length, filled);
        exit(1);
    }
    free(expect);
    free(reader.data);
}

static void test_sync_slow(void)
{
    setenv("VOID_LOG_SYNC", "1", 1);
    test_slow();
}

typedef struct { int count; } overflow_job;

static void *overflow_producer(void *arg)
{
    int count = ((overflow_job *)arg)->count;
    for (int i = 0; i < count; ++i) void_log("V %07d xxxxxxxxxxxxxxxxxxxxxx", i);
    return NULL;
}

static void test_overflow(void)
{
    fifo_reader reader;
    pthread_t reader_thread, producer;
    overflow_job job;
    char sample[64];
    int line_len, count;
    size_t filled = 0;
    char *expect;
    alarm(20);
    line_len = snprintf(sample, sizeof sample, "V %07d xxxxxxxxxxxxxxxxxxxxxx\n", 0);
    fifo_init(&reader, "/tmp/void-async-log/overflow.fifo");
    if (pthread_create(&reader_thread, NULL, read_when_released, &reader) != 0) exit(1);
    void_log_open(reader.path);
    wait_open(&reader);
    count = (int)(((size_t)LOG_RING_SIZE + (size_t)reader.cap + 65536u) / (size_t)line_len) + 1;
    job.count = count;
    expect = (char *)malloc((size_t)count * (size_t)line_len + 1);
    if (!expect) exit(1);
    if (pthread_create(&producer, NULL, overflow_producer, &job) != 0) exit(1);
    /* Let the ring and the pipe fill before the reader consumes them. */
    {
        struct timespec pause = { 0, 50000000 };
        nanosleep(&pause, NULL);
    }
    pthread_mutex_lock(&reader.mu);
    reader.go = 1;
    pthread_cond_signal(&reader.cv);
    pthread_mutex_unlock(&reader.mu);
    pthread_join(producer, NULL);
    void_log_flush();
    void_log_open(NULL);
    pthread_join(reader_thread, NULL);
    alarm(0);
    for (int i = 0; i < count; ++i) {
        int n = snprintf(expect + filled, (size_t)line_len + 1, "V %07d xxxxxxxxxxxxxxxxxxxxxx\n", i);
        if (n != line_len) exit(1);
        filled += (size_t)n;
    }
    if (reader.error || reader.length != filled || memcmp(reader.data, expect, filled) != 0) {
        printf("overflow content %zu wanted %zu error %d\n", reader.length, filled, reader.error);
        exit(1);
    }
    free(expect);
    free(reader.data);
}

static void check_fatal_file(void)
{
    size_t length = 0;
    char *data = read_file("/tmp/void-async-log/fatal.txt", &length);
    char *cursor;
    if (!data) { printf("fatal file missing\n"); exit(1); }
    cursor = data;
    for (int i = 0; i < 1000; ++i) {
        char line[32];
        int n = snprintf(line, sizeof line, "F %04d\n", i);
        char *found = strstr(cursor, line);
        if (!found) { printf("fatal missing %s", line); exit(1); }
        cursor = found + n;
    }
    if (!strstr(data, "[void] FATAL: marker-fatal\n")) { printf("fatal marker missing\n"); exit(1); }
    free(data);
}

static void check_signal_files(void)
{
    size_t length = 0;
    char *data = read_file("/tmp/void-async-log/signal.txt", &length);
    unsigned char journal[8];
    int fd;
    ssize_t n;
    if (!data) { printf("signal file missing\n"); exit(1); }
    for (int i = 0; i < 1000; ++i) {
        char line[32];
        snprintf(line, sizeof line, "G %04d\n", i);
        if (!strstr(data, line)) { printf("signal missing %s", line); exit(1); }
    }
    if (!strstr(data, "[void] host signal ")) { printf("signal line missing\n"); exit(1); }
    if (!strstr(data, "EAX=0x0000000013579bdf")
            || !strstr(data, "last entries: 0x0000000011001234")
            || !strstr(data, "0x0000000011005678->0x00000000f0000080")) {
        printf("signal lost guest registers or traces\n"); exit(1);
    }
    free(data);
    fd = open("/tmp/void-async-log/journal", O_RDONLY);
    n = fd >= 0 ? read(fd, journal, sizeof journal) : -1;
    if (fd >= 0) close(fd);
    if (n < 1 || journal[0] != (unsigned char)SIGABRT) {
        printf("crash journal first byte %d (read %zd)\n", n > 0 ? journal[0] : -1, n);
        exit(1);
    }
}

int main(void)
{
    if (mkdir("/tmp/void-async-log", 0700) != 0 && errno != EEXIST) {
        perror("mkdir");
        return 1;
    }
    expect_exit("order", test_order, 0);
    expect_exit("reopen", test_reopen, 0);
    expect_exit("startup", test_startup, 0);
    expect_exit("slow-async", test_slow, 0);
    expect_exit("slow-sync", test_sync_slow, 0);
    expect_exit("overflow", test_overflow, 0);
    expect_exit("fatal", test_fatal, 70);
    check_fatal_file();
    expect_signal("signal", test_signal, SIGABRT);
    check_signal_files();
    printf("PASS async log\n");
    return 0;
}
