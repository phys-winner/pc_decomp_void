#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

/* Use a new scratch filename for each invocation; never overwrite a file. */
int main(int argc, char **argv)
{
    if (argc != 2) { fprintf(stderr, "usage: probe NEW_SCRATCH_FILE\n"); return 2; }
    int fd = open(argv[1], O_CREAT | O_EXCL | O_RDWR, 0600);
    if (fd < 0) { perror("open"); return 1; }
    if (ftruncate(fd, 0x12a2e)) { perror("truncate"); return 1; }
    unsigned char *a = mmap(NULL, 0x13000, PROT_READ, MAP_SHARED, fd, 0);
    unsigned char *b = mmap(NULL, 0x13000, PROT_READ, MAP_SHARED, fd, 0);
    if (a == MAP_FAILED || b == MAP_FAILED) { perror("mmap"); return 1; }
    volatile unsigned char fault = a[0x12000] ^ b[0x12000];
    (void)fault;
    const unsigned char expected[] = {1, 0xee, 0x1d, 0, 0};
    unsigned char disk[5];
    if (pwrite(fd, expected, 5, 0x12a2e) != 5 || pread(fd, disk, 5, 0x12a2e) != 5) {
        perror("write/read"); return 1;
    }
    printf("pagesize=%ld pread=%02x%02x%02x%02x%02x before-remap=%02x%02x%02x%02x%02x before-madvise=%02x%02x%02x%02x%02x\n",
           sysconf(_SC_PAGESIZE), disk[0], disk[1], disk[2], disk[3], disk[4],
           a[0x12a2e], a[0x12a2f], a[0x12a30], a[0x12a31], a[0x12a32],
           b[0x12a2e], b[0x12a2f], b[0x12a30], b[0x12a31], b[0x12a32]);
    if (mmap(a, 0x13000, PROT_READ, MAP_SHARED | MAP_FIXED, fd, 0) == MAP_FAILED) { perror("remap"); return 1; }
    if (madvise(b, 0x13000, MADV_DONTNEED)) { perror("madvise"); return 1; }
    printf("after-remap=%02x%02x%02x%02x%02x after-madvise=%02x%02x%02x%02x%02x\n",
           a[0x12a2e], a[0x12a2f], a[0x12a30], a[0x12a31], a[0x12a32],
           b[0x12a2e], b[0x12a2f], b[0x12a30], b[0x12a31], b[0x12a32]);
    if (madvise(a, 0x13000, MADV_DONTNEED) || madvise(b, 0x13000, MADV_DONTNEED)) { perror("drop views"); return 1; }
    int err = posix_fadvise(fd, 0, 0x13000, POSIX_FADV_DONTNEED);
    if (err) { errno = err; perror("fadvise"); return 1; }
    printf("after-both-madvise-and-fadvise=%02x%02x%02x%02x%02x,%02x%02x%02x%02x%02x\n",
           a[0x12a2e], a[0x12a2f], a[0x12a30], a[0x12a31], a[0x12a32],
           b[0x12a2e], b[0x12a2f], b[0x12a30], b[0x12a31], b[0x12a32]);
    int ok = !memcmp(disk, expected, 5) && !memcmp(a + 0x12a2e, disk, 5) && !memcmp(b + 0x12a2e, disk, 5);
    munmap(a, 0x13000); munmap(b, 0x13000); close(fd);
    return ok ? 0 : 1;
}
