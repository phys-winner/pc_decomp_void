/* Exercise the guest-facing D3DX handler against both representations of each SM3 program. */
#include "void_shaderlib.h"
#include "void_shader_image_ref.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t guest[65536], args[3];
#define GPTR(a) ((uint8_t *)guest + (a))
#define MEM32(a) guest[(a) / 4u]
#define ARG(i) args[i]
#define WINAPI_EXPORT(lib, name, n) static int name(void)
#define D3D_OK 0
static const char packaged_cache_dir[] = "";
static int void_vm_readable(uint32_t address, uint32_t length) {
    return address <= sizeof guest && length <= sizeof guest - address;
}
void void_log(const char *fmt, ...) { (void)fmt; }
#include "semantics_handler.h"

enum { COUNT = 4, RAW_OUTPUT = 16, TOKEN_OUTPUT = 256, TOKEN = 512, CODE = 1024 };
static uint32_t query(uint32_t code, uint32_t out) {
    args[0] = code;
    args[1] = out;
    args[2] = COUNT;
    MEM32(COUNT) = UINT32_MAX;
    assert(D3DXGetShaderInputSemantics() == D3D_OK);
    assert(MEM32(COUNT) <= 16);
    return MEM32(COUNT);
}

static void check_raw(FILE *stream, uint32_t count) {
    for (uint32_t i = 0; i < count; ++i) {
        uint64_t material;
        uint32_t size, program;
        assert(fread(&material, sizeof material, 1, stream) == 1);
        assert(fread(&program, sizeof program, 1, stream) == 1);
        assert(fread(&size, sizeof size, 1, stream) == 1);
        assert(size <= sizeof guest - CODE && size >= 8);
        assert(fread(GPTR(CODE), 1, size, stream) == size);
        void_shader_token_write(GPTR(TOKEN), material, program, MEM32(CODE) == 0xffff0300u);
        uint32_t expected = query(CODE, RAW_OUTPUT);
        assert(query(TOKEN, 0) == expected);
        memset(GPTR(TOKEN_OUTPUT), 0xaa, 16 * 8 + 4);
        assert(query(TOKEN, TOKEN_OUTPUT) == expected);
        assert(!memcmp(GPTR(RAW_OUTPUT), GPTR(TOKEN_OUTPUT), 8 * expected));
        assert(MEM32(TOKEN_OUTPUT + expected * 8) == 0xaaaaaaaau);
    }
    assert(fgetc(stream) == EOF);
}

static void check_request(uint64_t identity, int expect_hit) {
    void_shader_view view;
    int found = void_shaderlib_find_family(identity, 0, 1, &view);
    if (!expect_hit) {
        assert(!found && view.absent && !view.bytecode);
        return;
    }
    assert(found && view.kind == VOID_SHADER_HIT && view.stage == 1);
    assert(view.bytecode_len == 32 && view.spirv && view.glsl);
    memcpy(GPTR(TOKEN), view.bytecode, 32);
    uint32_t count = query(TOKEN, RAW_OUTPUT);
    assert(count > 0);
    void_shader_token_write(GPTR(TOKEN), view.material, UINT32_MAX, view.stage);
    assert(query(TOKEN, TOKEN_OUTPUT) == count);
    assert(!memcmp(GPTR(RAW_OUTPUT), GPTR(TOKEN_OUTPUT), count * 8));
    void_shader_token_write(GPTR(TOKEN), view.material, view.program, !view.stage);
    assert(!query(TOKEN, TOKEN_OUTPUT));
}

int main(int argc, char **argv) {
    assert(argc >= 4);
    assert(!void_shaderlib_open(argv[1]) && void_shaderlib_native());
    FILE *stream = fopen(argv[2], "rb");
    assert(stream);
    uint32_t count = (uint32_t)strtoul(argv[3], NULL, 10);
    check_raw(stream, count);
    fclose(stream);
    for (int i = 4; i < argc; ++i) {
        assert(argv[i][0] == '+' || argv[i][0] == '-');
        check_request(strtoull(argv[i] + 1, NULL, 16), argv[i][0] == '+');
    }
    void_shader_token_write(GPTR(TOKEN), UINT64_MAX, UINT32_MAX, 1);
    assert(!query(TOKEN, TOKEN_OUTPUT));
    assert(!void_shaderlib_translated());
    printf("PASS %u SM3 programs, %d captured request lookups\n", count, argc - 4);
    void_shaderlib_close();
    return 0;
}
