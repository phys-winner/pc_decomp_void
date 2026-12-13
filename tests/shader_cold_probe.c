/* POSIX cold install: files/shadercache is not created. The map, library,
 * shaderwarm recipes, program cache and retired shader pack are siblings.
 * fopen of shadercache/../map must fail while that directory is absent.
 * This binary is the Linux proof. Windows fopen can normalize a missing "..". */
#include "void_shaderlib.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

void void_log(const char *fmt, ...) { (void)fmt; }

static int fail(const char *msg)
{
    printf("FAIL %s\n", msg);
    return 1;
}

static int lexical(void)
{
    char buf[80];
    char tiny[8];
    memset(tiny, 'Q', sizeof tiny);
    if (void_shader_sibling_path("files/shadercache", "void_shaderlib.map", buf, sizeof buf) != 0) return fail("files");
    if (strcmp(buf, "files/void_shaderlib.map") != 0) return fail("files result");
    if (void_shader_sibling_path("files/shadercache/", "shaderwarm", buf, sizeof buf) != 0) return fail("slash");
    if (strcmp(buf, "files/shaderwarm") != 0) return fail("slash result");
    if (void_shader_sibling_path("shadercache", "void_shaderlib.map", buf, sizeof buf) != 0) return fail("relative");
    if (strcmp(buf, "void_shaderlib.map") != 0) return fail("relative result");
    if (void_shader_sibling_path("/shadercache", "name", buf, sizeof buf) != 0) return fail("root child");
    if (strcmp(buf, "/name") != 0) return fail("root child result");
    if (void_shader_sibling_path("/shadercache/", "name", buf, sizeof buf) != 0) return fail("root slash");
    if (strcmp(buf, "/name") != 0) return fail("root slash result");
    if (void_shader_sibling_path("foo/shadercache/", "shaderwarm", buf, sizeof buf) != 0) return fail("foo");
    if (strcmp(buf, "foo/shaderwarm") != 0) return fail("foo result");
    if (void_shader_sibling_path("C:\\shadercache", "name", buf, sizeof buf) != 0) return fail("drive");
    if (strcmp(buf, "C:\\name") != 0) return fail("drive result");
    if (void_shader_sibling_path("C:/shadercache/", "programcache", buf, sizeof buf) != 0) return fail("drive slash");
    if (strcmp(buf, "C:/programcache") != 0) return fail("drive slash result");
    if (void_shader_sibling_path("/", "name", buf, sizeof buf) == 0) return fail("slash root");
    if (void_shader_sibling_path("\\", "name", buf, sizeof buf) == 0) return fail("backslash root");
    if (void_shader_sibling_path("C:\\", "name", buf, sizeof buf) == 0) return fail("drive root");
    if (void_shader_sibling_path("C:", "name", buf, sizeof buf) == 0) return fail("bare drive");
    if (void_shader_sibling_path("a/b", "", buf, sizeof buf) == 0) return fail("empty name");
    if (void_shader_sibling_path("a/b", ".", buf, sizeof buf) == 0) return fail("dot");
    if (void_shader_sibling_path("a/b", "..", buf, sizeof buf) == 0) return fail("dotdot");
    if (void_shader_sibling_path("a/b", "x/y", buf, sizeof buf) == 0) return fail("name slash");
    if (void_shader_sibling_path("/data/user/0/org.thevoid.port/files/shadercache", "void_shaderlib.map", tiny, 4) == 0)
        return fail("truncate accepted");
    if (tiny[0] != 0) return fail("truncate kept bytes");
    return 0;
}

static int read_magic(const char *path, const void *magic, size_t magic_n, const char *what)
{
    FILE *f = fopen(path, "rb");
    char got[8];
    if (!f) return fail(what);
    if (fread(got, 1, magic_n, f) != magic_n || memcmp(got, magic, magic_n) != 0) {
        fclose(f);
        return fail(what);
    }
    fclose(f);
    return 0;
}

static int open_named(const char *packaged, const char *leaf, const char *file, const void *magic, size_t magic_n, const char *what)
{
    char dir[1200], path[1400];
    if (void_shader_sibling_path(packaged, leaf, dir, sizeof dir) != 0) return fail(what);
    if (file && file[0]) snprintf(path, sizeof path, "%s/%s", dir, file);
    else snprintf(path, sizeof path, "%s", dir);
    return read_magic(path, magic, magic_n, what);
}

static int autoload_native(const char *packaged, int want_mapped)
{
    void_shader_view view;
    const uint32_t *code = NULL;
    uint32_t words = 0;
    if (void_shaderlib_autoload(packaged) != 0) return fail("autoload");
    if (!void_shaderlib_native()) return fail("not native");
    if (want_mapped && !void_shaderlib_is_mapped()) return fail("not mapped");
    if (!void_shaderlib_find(0, 1, &view) || view.kind != VOID_SHADER_STANDIN) return fail("stand-in");
    if (view.program != 0 || view.material != 1 || view.spirv_mod != 0 || !view.spirv) return fail("program 0");
    if (!void_shaderlib_spirv(0, &code, &words) || words < 6 || code[0] != 0x07230203u || code[5] != 0x11110000u)
        return fail("module 0");
    return 0;
}

int main(int argc, char **argv)
{
    char packaged[1200], trav[1400], map[1200];
    const char *env;
    FILE *f;
    int rc;
    if (argc != 3) return fail("args");
    env = getenv("VOID_SHADERLIB");
    if (env && env[0]) return fail("VOID_SHADERLIB is set");
    if (lexical()) return 1;
    snprintf(packaged, sizeof packaged, "%s/shadercache", argv[1]);
    /* A leftover empty directory from an earlier run would hide the miss. */
    mkdir(packaged, 0775);
    if (rmdir(packaged) != 0) return fail("remove shadercache");
    if (access(packaged, F_OK) == 0) return fail("shadercache still present");
    snprintf(trav, sizeof trav, "%s/../void_shaderlib.map", packaged);
    f = fopen(trav, "rb");
    if (f) {
        fclose(f);
        return fail("missing shadercache still traversed");
    }
    if (void_shader_sibling_path(packaged, "void_shaderlib.map", map, sizeof map) != 0) return fail("map path");
    f = fopen(map, "rb");
    if (!f) return fail("sibling map");
    fclose(f);
    if (autoload_native(packaged, 1)) return 1;
    void_shaderlib_close();
    if (mkdir(packaged, 0775) != 0) return fail("mkdir old cache");
    f = fopen(trav, "rb");
    if (!f) return fail("present shadercache did not traverse");
    fclose(f);
    if (autoload_native(packaged, 1)) return 1;
    void_shaderlib_close();
    if (rmdir(packaged) != 0) return fail("rmdir old cache");
    f = fopen(trav, "rb");
    if (f) {
        fclose(f);
        return fail("removed shadercache still traversed");
    }
    if (autoload_native(packaged, 1)) return 1;
    rc = open_named(packaged, "shaderwarm", "0000000000000001.bin", "VSW1", 4, "recipe");
    if (rc) return rc;
    rc = open_named(packaged, "shaderpack.bin", "", "VSPK", 4, "pack");
    if (rc) return rc;
    rc = open_named(packaged, "programcache", "0000000000000002.bin", "PCCH", 4, "programcache");
    if (rc) return rc;
    void_shaderlib_close();
    snprintf(packaged, sizeof packaged, "%s/shadercache", argv[2]);
    if (autoload_native(packaged, 1)) return 1;
    printf("PASS cold path: absent shadercache, mapped sibling autoload, recipe, pack, program cache, bin fallback\n");
    void_shaderlib_close();
    return 0;
}
