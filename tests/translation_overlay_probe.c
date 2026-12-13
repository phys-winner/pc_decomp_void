/* Runs the production translation overlay and files.c path helpers. */
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <direct.h>
#include <errno.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define strcasecmp _stricmp
#define strncasecmp _strnicmp
#define strtok_r strtok_s
#define WIN_MAX_PATH 260
typedef int pthread_mutex_t;
#define PTHREAD_MUTEX_INITIALIZER 0
static int pthread_mutex_lock(pthread_mutex_t *p) { (void)p; return 0; }
static int pthread_mutex_unlock(pthread_mutex_t *p) { (void)p; return 0; }
void void_log(const char *fmt, ...) { (void)fmt; }

static int g_dir_reads, g_opens;
struct dirent { char d_name[MAX_PATH]; };
typedef struct { HANDLE search; WIN32_FIND_DATAA data; int first; struct dirent entry; } DIR;
static DIR *opendir(const char *path) {
    char pattern[1400];
    snprintf(pattern, sizeof pattern, "%s/*", path);
    DIR *d = (DIR *)calloc(1, sizeof *d);
    if (!d) return NULL;
    d->search = FindFirstFileA(pattern, &d->data);
    if (d->search == INVALID_HANDLE_VALUE) { free(d); errno = ENOENT; return NULL; }
    d->first = 1;
    ++g_dir_reads;
    return d;
}
/* resolve_component's unlistable-directory fallback. Not a stat() macro:
 * the overlay's own link check is FindFirstFileA and must see reparse points. */
static int lstat(const char *path, struct stat *st) {
    WIN32_FILE_ATTRIBUTE_DATA info;
    memset(st, 0, sizeof *st);
    if (!GetFileAttributesExA(path, GetFileExInfoStandard, &info)) return -1;
    st->st_mode = (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ? _S_IFDIR : _S_IFREG;
    return 0;
}
static struct dirent *readdir(DIR *d) {
    if (d->first) d->first = 0;
    else if (!FindNextFileA(d->search, &d->data)) return NULL;
    snprintf(d->entry.d_name, sizeof d->entry.d_name, "%s", d->data.cFileName);
    return &d->entry;
}
static int closedir(DIR *d) { FindClose(d->search); free(d); return 0; }

static char game_root[1024], data_root[1024];
static uint32_t void_tick_ms(void) { return 1; }

#include "path-fixture.h"
#include "translation_overlay.h"

static void set_root(const char *path)
{
    snprintf(game_root, sizeof game_root, "%s", path);
    for (char *p = game_root; *p; ++p) if (*p == '\\') *p = '/';
    size_t n = strlen(game_root);
    while (n > 3 && game_root[n - 1] == '/') game_root[--n] = 0;
    translation_overlay_reset();
}

static void normal_resolve(const char *norm, char *out, size_t cap, int *parent, int *exists)
{
    static const char prefix[] = "C:\\Games\\The Void";
    snprintf(out, cap, "%s", game_root);
    *parent = 0;
    *exists = 0;
    size_t prefix_len = sizeof prefix - 1;
    if (strncasecmp(norm, prefix, prefix_len) || (norm[prefix_len] != 0 && norm[prefix_len] != '\\')) return;
    const char *rest = norm + prefix_len;
    int ok = 1, found = 1;
    while (*rest) {
        while (*rest == '\\') ++rest;
        if (!*rest) break;
        char component[512];
        size_t k = 0;
        while (rest[k] && rest[k] != '\\' && k + 1 < sizeof component) { component[k] = rest[k]; ++k; }
        component[k] = 0;
        rest += k;
        int last = !*rest || (*rest == '\\' && !rest[1]);
        if (!ok) {
            size_t n = strlen(out);
            snprintf(out + n, cap - n, "/%s", component);
        } else {
            found = resolve_component(out, cap, component);
            if (found != 1 && !last) ok = 0;
        }
    }
    *parent = ok;
    *exists = ok && found == 1;
}

static void lookup(const char *windows, int list)
{
    char norm[1024];
    if (!normalize(windows, norm, sizeof norm)) {
        printf("LOOKUP overlay=0 parent=0 exists=0 opens=%d host= names=\n", g_opens);
        return;
    }
    int parent = 0, exists = 0;
    /* Directory reads made by the overlay. The normal data walk below is the
     * ordinary lookup and is not part of that count. */
    int reads = g_dir_reads;
    char *over = translation_overlay_host(norm, &parent, &exists);
    g_opens += g_dir_reads - reads;
    char host[2048];
    int overlay = over != NULL;
    if (over) {
        snprintf(host, sizeof host, "%s", over);
        free(over);
    } else {
        normal_resolve(norm, host, sizeof host, &parent, &exists);
    }
    char names[2048];
    names[0] = 0;
    if (list && exists) {
        DIR *dir = opendir(host);
        if (dir) {
            size_t used = 0;
            struct dirent *entry;
            while ((entry = readdir(dir))) {
                if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
                int n = snprintf(names + used, sizeof names - used, "%s%s", used ? "|" : "", entry->d_name);
                if (n < 0 || (size_t)n >= sizeof names - used) break;
                used += (size_t)n;
            }
            closedir(dir);
        }
    }
    printf("LOOKUP overlay=%d parent=%d exists=%d opens=%d host=%s names=%s\n",
        overlay, parent, exists, g_opens, host, names);
}

int main(void)
{
    char line[1200];
    while (fgets(line, sizeof line, stdin)) {
        char *nl = strchr(line, '\n');
        if (nl) *nl = 0;
        if (!strncmp(line, "root ", 5)) set_root(line + 5);
        else if (!strcmp(line, "reset")) translation_overlay_reset();
        else if (!strncmp(line, "lookup ", 7)) lookup(line + 7, 0);
        else if (!strncmp(line, "list ", 5)) lookup(line + 5, 1);
        else if (!strcmp(line, "opens")) printf("OPENS %d\n", g_opens);
        else if (!strcmp(line, "quit")) break;
    }
    return 0;
}
