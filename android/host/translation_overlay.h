/* Loose Tension translation placed beside the game instead of inside data/.
 * Include this from files.c immediately after resolve_component. It calls
 * that static helper and dir_lookup (through it). Do not compile this as its
 * own translation unit.
 *
 * Supported case, and only this case: a normalized path
 * C:\Games\The Void\data\<Properties|Sounds|Textures>\...
 * whose data\<Resource> directory is absent. The same resource directory
 * (any case) directly under the game root is then used for the rest of the
 * path, including a directory probe and FindFirstFile (FindFirstFile passes
 * the directory to to_host). Profile overrides are applied by override_path
 * before this helper, and a real data\<Resource> directory wins entirely.
 * The two trees are not merged: enumeration order and asset priority inside
 * an existing data\<Resource> stay exactly the normal directory listing.
 * Symlinks and any component whose real path leaves the game root are
 * rejected by declining the overlay (the caller keeps the normal data walk,
 * which does not open the root copy). No other loose roots are consulted.
 * When none of the three directories sit at the game root, a lookup does
 * not list the disk. */
#ifndef TRANSLATION_OVERLAY_H
#define TRANSLATION_OVERLAY_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <strings.h>
#endif

static int translation_roots_ready;
static int translation_root_mask; /* bit 0 Properties, 1 Sounds, 2 Textures */

static void translation_overlay_reset(void)
{
    translation_roots_ready = 0;
    translation_root_mask = 0;
}

static int translation_kind(const char *name)
{
    if (!strcasecmp(name, "Properties")) return 0;
    if (!strcasecmp(name, "Sounds")) return 1;
    if (!strcasecmp(name, "Textures")) return 2;
    return -1;
}

static void translation_slashes(char *path)
{
    for (char *p = path; *p; ++p) if (*p == '\\') *p = '/';
}

static int translation_realpath(const char *path, char *out, size_t cap)
{
#ifdef _WIN32
    if (!_fullpath(out, path, cap)) return 0;
#else
    char *resolved = realpath(path, NULL);
    if (!resolved) return 0;
    size_t length = strlen(resolved);
    if (length >= cap) { free(resolved); return 0; }
    memcpy(out, resolved, length + 1);
    free(resolved);
#endif
    translation_slashes(out);
    return 1;
}

static int translation_is_link(const char *path)
{
#ifdef _WIN32
    WIN32_FIND_DATAA data;
    HANDLE found = FindFirstFileA(path, &data);
    if (found == INVALID_HANDLE_VALUE) return 0;
    FindClose(found);
    return (data.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
#else
    struct stat st;
    if (lstat(path, &st)) return 0;
    return S_ISLNK(st.st_mode);
#endif
}

static int translation_inside_root(const char *path)
{
    if (translation_is_link(path)) return 0;
    char resolved[2048], root[2048];
    if (!translation_realpath(path, resolved, sizeof resolved)) return 0;
    if (!translation_realpath(game_root, root, sizeof root)) return 0;
    size_t n = strlen(root);
    while (n > 1 && root[n - 1] == '/') root[--n] = 0;
#ifdef _WIN32
    if (_strnicmp(resolved, root, (unsigned)n)) return 0;
#else
    if (strncmp(resolved, root, n)) return 0;
#endif
    return resolved[n] == 0 || resolved[n] == '/';
}

static void translation_roots_ensure(void)
{
    if (translation_roots_ready || !game_root[0]) return;
    translation_roots_ready = 1;
    translation_root_mask = 0;
    static const char *names[] = {"Properties", "Sounds", "Textures"};
    for (int i = 0; i < 3; ++i) {
        char host[2048];
        snprintf(host, sizeof host, "%s", game_root);
        if (resolve_component(host, sizeof host, names[i]) != 1) continue;
        if (translation_is_link(host) || !translation_inside_root(host)) continue;
#ifdef _WIN32
        DWORD attr = GetFileAttributesA(host);
        if (attr == INVALID_FILE_ATTRIBUTES || !(attr & FILE_ATTRIBUTE_DIRECTORY)) continue;
#else
        struct stat st;
        if (stat(host, &st) || !S_ISDIR(st.st_mode)) continue;
#endif
        translation_root_mask |= 1 << i;
    }
    if (translation_root_mask)
        void_log("[void] loose translation at the game root (mask %d); data\\ still wins", translation_root_mask);
}

/* malloc'd host path when the loose root applies, otherwise NULL.
 * parent_exists / exists match to_host_found. NULL leaves the normal walk
 * unchanged, including every path that is not one of the three resources. */
static char *translation_overlay_host(const char *norm, int *parent_exists, int *exists)
{
    static const char prefix[] = "C:\\Games\\The Void\\data\\";
    if (!norm || strncasecmp(norm, prefix, sizeof prefix - 1)) return NULL;
    const char *rest = norm + sizeof prefix - 1;
    char resource[64];
    size_t rk = 0;
    while (rest[rk] && rest[rk] != '\\' && rk + 1 < sizeof resource) { resource[rk] = rest[rk]; ++rk; }
    resource[rk] = 0;
    int kind = resource[0] ? translation_kind(resource) : -1;
    if (kind < 0) return NULL;
    translation_roots_ensure();
    if (!(translation_root_mask & (1 << kind))) return NULL;

    char probe[2048];
    snprintf(probe, sizeof probe, "%s", game_root);
    if (resolve_component(probe, sizeof probe, "data") == 1) {
        if (resolve_component(probe, sizeof probe, resource) == 1) return NULL;
    }

    char *host = (char *)malloc(2048);
    if (!host) return NULL;
    snprintf(host, 2048, "%s", game_root);
    int ok = 1, found = 1;
    const char *p = rest;
    while (*p) {
        while (*p == '\\') ++p;
        if (!*p) break;
        char component[512];
        size_t k = 0;
        while (p[k] && p[k] != '\\' && k + 1 < sizeof component) { component[k] = p[k]; ++k; }
        component[k] = 0;
        p += k;
        if (!strcmp(component, ".") || !strcmp(component, "..")) { free(host); return NULL; }
        int last = !*p || (*p == '\\' && !p[1]);
        if (!ok) {
            size_t len = strlen(host);
            snprintf(host + len, 2048 - len, "/%s", component);
            continue;
        }
        found = resolve_component(host, 2048, component);
        if (found == 1 && (translation_is_link(host) || !translation_inside_root(host))) {
            free(host);
            return NULL;
        }
        if (found != 1 && !last) ok = 0;
    }
    if (parent_exists) *parent_exists = ok;
    if (exists) *exists = ok && found == 1;
    return host;
}

#endif
