#include <assert.h>
#include <direct.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The packaged shader cache and shader pack are not shader answers. Profile
 * .bin/.err files still are. void_shaderlib_native is stubbed off, so a profile
 * answer is returned unchanged. */
#define F_OK 0
#define access _access
static void void_log(const char *fmt, ...) { (void)fmt; }

/* Android atomics are compiled by the native build; this checks cache I/O policy. */
#define atomic_fetch_add_explicit(p, value, order) (*(p) += (value))
#define atomic_load_explicit(p, order) (*(p))
#define atomic_store_explicit(p, value, order) (*(p) = (value))
#define atomic_compare_exchange_strong_explicit(p, expected, value, success, failure) \
    ((*(p) == *(expected)) ? (*(p) = (value), 1) : (*(expected) = *(p), 0))
#define E_FAIL_ 0x80004005u
static uint32_t cache_responses;
static uint64_t missing_shader;
static uint64_t missing_family;
typedef struct { uint8_t *bytecode; uint32_t size; } d3d_shader;
static d3d_shader *failed_vs, *failed_ps;
static uint64_t failed_program;
static char packaged_cache_dir[1024], profile_dir[1024], result_data[4096];
static char learned_cache_dir[1100];   /* the 2009 device's own answers: none in these cases */
typedef struct { uint32_t data; } dxbuffer_t;
static dxbuffer_t result_buffer = { 1 };
#define GPTR(value) (result_data)
static const char *void_data_dir(void) { return profile_dir; }
static void *void_com_host(uint32_t buffer) { assert(buffer == 1); return &result_buffer; }
static uint32_t make_buffer(const void *bytes, uint32_t size)
{
    assert(size < sizeof result_data);
    memcpy(result_data, bytes, size);
    result_data[size] = 0;
    return 1;
}
static unsigned cache_file_probes;
static int saw_packaged_read;
static char *read_all(const char *path, size_t *size)
{
    ++cache_file_probes;
    if (strstr(path, "packaged") || strstr(path, "shaderpack")) saw_packaged_read = 1;
    FILE *file = fopen(path, "rb");
    if (!file) return NULL;
    assert(!fseek(file, 0, SEEK_END));
    long length = ftell(file);
    assert(length >= 0 && !fseek(file, 0, SEEK_SET));
    char *bytes = malloc((size_t)length + 1);
    assert(bytes && fread(bytes, 1, (size_t)length, file) == (size_t)length);
    bytes[length] = 0;
    assert(!fclose(file));
    *size = (size_t)length;
    return bytes;
}

/* Still compiled into d3dx9.c. cache_answer does not call it. */
static int shader_pack_answer(uint64_t h, uint32_t *out, uint32_t *hr, int binary)
{
    (void)h; (void)out; (void)hr; (void)binary;
    return 0;
}

#include "void_shaderlib.h"
int void_shaderlib_native(void) { return 0; }
int void_shader_token_ok(const void *code, uint32_t size) { (void)code; (void)size; return 0; }
int void_shaderlib_find_bytecode(const void *bytecode, uint32_t size, void_shader_view *out)
{
    (void)bytecode; (void)size; if (out) memset(out, 0, sizeof *out); return 0;
}
void void_shader_token_write(uint8_t out[32], uint64_t material, uint32_t program, int stage)
{
    (void)out; (void)material; (void)program; (void)stage;
}
uint64_t void_shader_bytecode_key(const void *bytecode, uint32_t size)
{
    (void)bytecode; (void)size; return 0;
}

#include "cache-answer.h"

static void put(const char *dir, const char *suffix, const char *contents)
{
    char path[1200];
    snprintf(path, sizeof path, "%s/0000000000000001.%s", dir, suffix);
    FILE *file = fopen(path, "wb");
    assert(file && fputs(contents, file) >= 0 && !fclose(file));
}
static void erase(const char *dir, const char *suffix)
{
    char path[1200];
    snprintf(path, sizeof path, "%s/0000000000000001.%s", dir, suffix);
    assert(!remove(path));
}
static void put_binary(const char *dir, const void *contents, size_t size)
{
    char path[1200];
    snprintf(path, sizeof path, "%s/0000000000000001.bin", dir);
    FILE *file = fopen(path, "wb");
    assert(file && fwrite(contents, 1, size, file) == size && !fclose(file));
}
static void expect(int answer, uint32_t hr, const char *contents)
{
    uint32_t out = 0, code = 0, previous = void_d3dx_cache_responses();
    assert(cache_answer(1, &out, &code, 0) == answer);
    assert(code == hr);
    assert(void_d3dx_cache_responses() == previous + (answer != 0));
    if (contents) assert(out == 1 && !strcmp(result_data, contents));
    else assert(out == 0);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    char profile_cache[1100], packaged[1100];
    snprintf(profile_dir, sizeof profile_dir, "%s/profile", argv[1]);
    assert(!_mkdir(profile_dir));
    snprintf(profile_cache, sizeof profile_cache, "%s/shadercache", profile_dir);
    assert(!_mkdir(profile_cache));
    snprintf(packaged, sizeof packaged, "%s/packaged", argv[1]);
    assert(!_mkdir(packaged));

    expect(0, 0, NULL);
    assert(cache_file_probes == 2); /* Profile .bin then profile .err. The packaged dir is not opened. */
    put(packaged, "bin", "packaged-bytecode");
    void_d3dx_set_packaged_cache_dir(packaged);
    expect(0, 0, NULL);
    put(profile_cache, "bin", "profile-bytecode");
    expect(1, 0, "profile-bytecode");
    erase(profile_cache, "bin");
    put(profile_cache, "err", "hr=80004005\nprofile-error");
    expect(-1, 0x80004005u, "profile-error");
    put(packaged, "err", "hr=8876086c\npackaged-error");
    put(packaged, "bin", "packaged-bytecode");
    expect(-1, 0x80004005u, "profile-error"); /* A packaged success does not hide a profile error. */
    erase(profile_cache, "err");
    put(profile_cache, "bin", "profile-bytecode");
    expect(1, 0, "profile-bytecode");
    erase(profile_cache, "bin");
    expect(0, 0, NULL);
    snprintf(profile_dir, sizeof profile_dir, "%s/another-profile", argv[1]);
    expect(0, 0, NULL); /* Another profile does not inherit the packaged bytes. */
    snprintf(profile_dir, sizeof profile_dir, "%s/profile", argv[1]);
    put(packaged, "bin", "");
    put(packaged, "err", "");
    expect(0, 0, NULL);
    assert(void_d3dx_missing_shader() == 0);
    shader_missing(123, 1); assert(void_d3dx_missing_shader() == 123);
    shader_missing(456, 0); assert(void_d3dx_missing_shader() == 123);
    shader_missing(456, 1); assert(void_d3dx_missing_shader() == 456);
    shader_missing(456, 0); assert(void_d3dx_missing_shader() == 0);
    shader_family_result(123, 90, 1); assert(void_d3dx_missing_shader() == 123);
    shader_family_result(456, 91, 0); assert(void_d3dx_missing_shader() == 123);
    shader_family_result(456, 90, 0); assert(void_d3dx_missing_shader() == 0);
    shader_family_result(123, 90, 1);
    void_d3dx_shader_failure(789, 1);
    shader_family_result(456, 90, 0); assert(void_d3dx_missing_shader() == 789);
    void_d3dx_shader_failure(789, 0); assert(void_d3dx_missing_shader() == 0);
    uint32_t valid[] = {0xffff0300, 0x0000ffff};
    uint32_t truncated[] = {0xffff0300, 0};
    uint32_t token[] = {0x4B545356u, 0x0005FFFEu, 0x31745376u, 0, 0, 0, 0xffffffffu, 0x0000ffffu};
    assert(cache_bytecode_valid((const char *)valid, sizeof valid));
    assert(!cache_bytecode_valid((const char *)valid, sizeof valid - 1));
    assert(!cache_bytecode_valid((const char *)truncated, sizeof truncated));
    assert(!cache_bytecode_valid("corrupt!", 8));
    assert(!cache_bytecode_valid((const char *)token, sizeof token));
    put_binary(packaged, valid, sizeof valid);
    snprintf(profile_dir, sizeof profile_dir, "%s/profile", argv[1]);
    put_binary(profile_cache, truncated, sizeof truncated);
    uint32_t out = 0, hr = 0;
    assert(cache_answer(1, &out, &hr, 1) == 0);
    erase(profile_cache, "bin");
    put_binary(profile_cache, valid, sizeof valid);
    assert(cache_answer(1, &out, &hr, 1) == 1 && out == 1 && !memcmp(result_data, valid, sizeof valid));
    erase(profile_cache, "bin");
    assert(cache_answer(1, &out, &hr, 1) == 0);
    assert(!saw_packaged_read);
    d3d_shader vs = {(uint8_t *)valid, sizeof valid}, ps = {(uint8_t *)truncated, sizeof truncated};
    shader_draw_result(&vs, &ps, 1);
    uint64_t failed = void_d3dx_missing_shader(); assert(failed != 0);
    shader_draw_result(&vs, NULL, 0); assert(void_d3dx_missing_shader() == failed);
    shader_draw_result(&vs, &ps, 1); assert(void_d3dx_missing_shader() == failed);
    shader_draw_result(&vs, &ps, 0); assert(void_d3dx_missing_shader() == 0);
    puts("PASS: profile cache only, packaged cache ignored, tokens are not SM bytecode");
    return 0;
}
