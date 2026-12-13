#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mojoshader.h"

typedef struct Buffer Buffer;
typedef struct {
    HRESULT (__stdcall *QueryInterface)(Buffer *, const void *, void **);
    ULONG (__stdcall *AddRef)(Buffer *);
    ULONG (__stdcall *Release)(Buffer *);
    void *(__stdcall *GetBufferPointer)(Buffer *);
    DWORD (__stdcall *GetBufferSize)(Buffer *);
} BufferVtbl;
struct Buffer { const BufferVtbl *v; };
typedef HRESULT (__stdcall *assemble_t)(const char *, UINT, const void *, void *, DWORD, Buffer **, Buffer **);
typedef HRESULT (__stdcall *disassemble_t)(const DWORD *, BOOL, const char *, Buffer **);


#include "disassembly-size.h"
#include "void_shaderlib.h"

#define D3D_OK 0u
#define D3DXERR_INVALIDDATA 0x88760b59u
#define WINAPI_EXPORT(module, name, argc) static uint32_t name(void)
#define GPTR(va) ((uint8_t *)guest + (va))
#define MEM32(va) guest[(va) / 4]
#define ARG(n) args[n]

static uint32_t guest[512];
static uint32_t args[7];
static unsigned cache_calls;
static size_t buffer_size;
static const void *packed_code;
static uint32_t packed_size;
typedef struct { uint32_t data; } dxbuffer_t;
typedef int void_com_object;

static uint32_t make_buffer(const void *data, uint32_t size)
{
    assert(size <= 512);
    memcpy(GPTR(1024), data, size);
    buffer_size = size;
    return 1024;
}

static int shader_service(uint32_t src, uint32_t len, uint32_t defines, uint32_t include,
    const char *function, const char *profile, uint32_t flags, uint32_t *out, uint32_t *hr)
{
    ++cache_calls;
    return 0;
}

static void *void_com_host(uint32_t object) { assert(!"unexpected compiler error"); return NULL; }
static void void_com_release(void_com_object *object) { assert(!"unexpected compiler error"); }
static void void_log(const char *fmt, ...) {}
static uint64_t void_monotonic_ns(void) { return UINT64_C(5000000000); }

static uint64_t fnv(uint64_t h, const void *data, size_t n)
{
    const uint8_t *p = data;
    for (size_t i = 0; i < n; ++i) h = (h ^ p[i]) * UINT64_C(0x100000001b3);
    return h;
}

uint64_t void_shader_bytecode_key(const void *code, uint32_t size) { return fnv(VOID_FNV_OFFSET, code, size); }
static const char *void_d3dx_packaged_cache_dir(void) { return ""; }
int void_shaderlib_autoload(const char *path) { return 0; }
int void_shaderlib_native(void) { return 0; }
int void_shaderlib_find(uint64_t identity, uint64_t material, void_shader_view *out)
{
    memset(out, 0, sizeof *out);
    out->bytecode = packed_code;
    out->bytecode_len = packed_size;
    return 1;
}

#include "disassembly-roundtrip.h"

static uint32_t assemble_listing(const char *text)
{
    args[0] = 64;
    args[1] = (uint32_t)strlen(text);
    args[5] = 256;
    args[6] = 260;
    strcpy((char *)GPTR(args[0]), text);
    return D3DXAssembleShader();
}

static void check_marker_roundtrip(void)
{
    const uint32_t vs[] = {0xfffe0300, 0x0000ffff};
    const uint32_t ps[] = {0xffff0300, 0x0000ffff};
    char v[64], p[64];
    snprintf(v, sizeof v, "// void-shader %016llx\n", (unsigned long long)void_shader_bytecode_key(vs, sizeof vs));
    snprintf(p, sizeof p, "// void-shader %016llx\n", (unsigned long long)void_shader_bytecode_key(ps, sizeof ps));
    memcpy(GPTR(512), vs, sizeof vs);
    memcpy(GPTR(544), ps, sizeof ps);
    remember_disassembly(v, strlen(v), 512, sizeof vs);
    remember_disassembly(p, strlen(p), 544, sizeof ps);
    assert(assemble_listing(p) == D3D_OK && MEM32(256) == 1024 && MEM32(260) == 0);
    assert(buffer_size == sizeof ps && !memcmp(GPTR(1024), ps, sizeof ps));
    assert(assemble_listing(v) == D3D_OK && !memcmp(GPTR(1024), vs, sizeof vs));
    assert(cache_calls == 0);

    const char *listing = "vs_3_0\nmov o0, v0\n";
    for (int i = 0; i < 16; ++i) remember_disassembly(listing, strlen(listing), 512, sizeof vs);
    packed_code = ps;
    packed_size = sizeof ps;
    assert(assemble_listing(p) == D3D_OK && !memcmp(GPTR(1024), ps, sizeof ps));
    assert(assemble_listing(v) == D3DXERR_INVALIDDATA && MEM32(256) == 0);
    assert(cache_calls == 0);

    assert(assemble_listing("// header\r\n   vs_3_0 \r\nmov o0, v0 \t\nend\n") == D3D_OK);
    assert(!memcmp(GPTR(1024), vs, sizeof vs) && cache_calls == 1);
    for (int i = 0; i < 16; ++i) free(disassemblies[i].code);
    puts("PASS: distinct port markers, exact lookup after eviction, ordinary assembly normalization");
}

static char *instructions(const char *text)
{
    char *result = calloc(strlen(text) + 1, 1), *out = result;
    assert(result);
    while (*text) {
        while (*text == ' ' || *text == '\t' || *text == '\r' || *text == '\n') ++text;
        const char *end = strchr(text, '\n');
        if (!end) end = text + strlen(text);
        if (text[0] != '/' || text[1] != '/') {
            const char *last = end;
            while (last > text && (last[-1] == ' ' || last[-1] == '\t' || last[-1] == '\r')) --last;
            memcpy(out, text, (size_t)(last - text));
            out += last - text;
            if (last > text) *out++ = '\n';
        }
        text = *end ? end + 1 : end;
    }
    return result;
}

int main(int argc, char **argv)
{
    assert(argc > 1);
    check_marker_roundtrip();
    HMODULE dll = LoadLibraryA("d3dx9_36.dll");
    assemble_t assemble = dll ? (assemble_t)GetProcAddress(dll, "D3DXAssembleShader") : NULL;
    disassemble_t disassemble = dll ? (disassemble_t)GetProcAddress(dll, "D3DXDisassembleShader") : NULL;
    assert(assemble && disassemble);
    assert(disassembly_text_size("vs_1_1\nmov oPos, v0\nend\n") == strlen("vs_1_1\nmov oPos, v0\n"));
    assert(disassembly_text_size("vs_1_1\r\nmov oPos, v0\r\nend\r\n") == strlen("vs_1_1\r\nmov oPos, v0\r\n"));
    assert(disassembly_text_size("vs_3_0\nendloop\n") == strlen("vs_3_0\nendloop\n"));
    assert(disassembly_text_size("// the end\n") == strlen("// the end\n"));
    assert(disassembly_text_size("") == 0);
    for (int i = 1; i < argc; ++i) {
        FILE *file = fopen(argv[i], "rb");
        assert(file && !fseek(file, 0, SEEK_END));
        long length = ftell(file);
        assert(length > 4 && !fseek(file, 0, SEEK_SET));
        unsigned char *bytecode = malloc((size_t)length);
        assert(bytecode && fread(bytecode, 1, (size_t)length, file) == (size_t)length);
        fclose(file);
        const MOJOSHADER_parseData *mojo = MOJOSHADER_parse(MOJOSHADER_PROFILE_D3D, "main", bytecode,
            (unsigned int)length, NULL, 0, NULL, 0, NULL, NULL, NULL);
        assert(mojo && !mojo->error_count);
        Buffer *bad = NULL, *errors = NULL, *assembled = NULL, *original_text = NULL, *roundtrip_text = NULL;
        HRESULT hr = assemble(mojo->output, mojo->output_len, NULL, NULL, 0, &bad, &errors);
        assert(FAILED(hr) && !bad && errors);
        assert(strstr(errors->v->GetBufferPointer(errors), "end"));
        errors->v->Release(errors); errors = NULL;
        size_t valid_length = disassembly_text_size(mojo->output);
        hr = assemble(mojo->output, (UINT)valid_length, NULL, NULL, 0, &assembled, &errors);
        if (FAILED(hr)) fprintf(stderr, "assembly failed: %s\n%s\n", argv[i],
            errors ? (char *)errors->v->GetBufferPointer(errors) : "no diagnostic");
        assert(SUCCEEDED(hr) && assembled);
        assert(SUCCEEDED(disassemble((DWORD *)bytecode, FALSE, NULL, &original_text)));
        assert(SUCCEEDED(disassemble(assembled->v->GetBufferPointer(assembled), FALSE, NULL, &roundtrip_text)));
        char *a = instructions(original_text->v->GetBufferPointer(original_text));
        char *b = instructions(roundtrip_text->v->GetBufferPointer(roundtrip_text));
        if (strcmp(a, b)) fprintf(stderr, "instruction mismatch: %s\nORIGINAL:\n%s\nROUNDTRIP:\n%s\n", argv[i], a, b);
        assert(!strcmp(a, b));
        free(a); free(b); free(bytecode);
        original_text->v->Release(original_text); roundtrip_text->v->Release(roundtrip_text);
        assembled->v->Release(assembled); if (errors) errors->v->Release(errors);
        MOJOSHADER_freeParseData(mojo);
    }
    printf("PASS: %d real shader variants; original Mojo END rejected; normalized Windows assembly preserves all instructions\n", argc - 1);
    return 0;
}
