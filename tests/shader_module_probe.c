/* Long-lived shader objects against the production module cache.
 * The driver stub copies SPIR-V and hands back distinct handles. It does not
 * draw. A reused decode-buffer address must not alias two module handles. */
#define VOID_VK_MODULE_TEST 1
#include "d3d9_vk_modules.h"
#include "void_shaderlib.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void void_log(const char *fmt, ...) { (void)fmt; }

enum { STUB_MAX = 16, STUB_WORDS = 128 };

static int stub_calls;
static uint32_t stub_copy[STUB_MAX][STUB_WORDS];
static uint32_t stub_n[STUB_MAX];
static const uint32_t *stub_ptr[STUB_MAX];

VkResult void_vk_shader_module(const uint32_t *code, uint32_t words, VkShaderModule *out)
{
    if (!code || !out || words < 5 || words > STUB_WORDS || stub_calls >= STUB_MAX) return -1;
    memcpy(stub_copy[stub_calls], code, (size_t)words * 4u);
    stub_n[stub_calls] = words;
    stub_ptr[stub_calls] = code;
    *out = (VkShaderModule)(0xA001u + (unsigned)stub_calls);
    ++stub_calls;
    return VK_SUCCESS;
}

static int fail(const char *msg)
{
    printf("FAIL %s\n", msg);
    return 1;
}

static int same_copy(int slot, const uint32_t *expect, uint32_t words)
{
    return stub_n[slot] == words && memcmp(stub_copy[slot], expect, (size_t)words * 4u) == 0;
}

int main(int argc, char **argv)
{
    void_shader_view stand, hit, rep;
    d3d_shader shader_a, shader_hit, shader_c, shader_b, shader_new, immortal, present;
    const uint32_t *live = NULL;
    uint32_t words = 0, lo = 0, hi = 0, gen, calls;
    uint32_t expect[8];
    VkShaderModule handle_a, handle_hit, handle_b, handle_new, handle_imm, handle_present;
    const uint32_t *ptr_a;
    uint32_t reuse_mod = 0;
    int saw_reuse = 0;
    uint64_t material = 0;
    uint32_t program = 0;
    int stage = -1;
    static const uint32_t present_spv[5] = {0x07230203u, 0x00010000u, 0x11u, 0x22u, 0x33u};
    if (argc != 2) return fail("args");
    if (getenv("VOID_SHADERLIB") && getenv("VOID_SHADERLIB")[0]) return fail("VOID_SHADERLIB is set");
    if (void_shaderlib_open(argv[1]) != 0 || !void_shaderlib_native()) return fail("open");
    memset(&stand, 0, sizeof stand);
    memset(&shader_a, 0, sizeof shader_a);
    if (!void_shaderlib_find(0, 1, &stand) || stand.kind != VOID_SHADER_STANDIN) return fail("stand-in kind");
    if (!stand.spirv || stand.spirv_mod == 0xffffffffu) return fail("stand-in has no module");
    if (!void_shader_token_read(stand.bytecode, stand.bytecode_len, &material, &program, &stage)) return fail("token");
    if (material != 1 || program != 0 || stage != 1 || stand.material != 1 || stand.program != 0) return fail("material");
    if (void_shaderlib_program_material(0) != 1) return fail("program material");
    d3d_shader_retain_spirv(&shader_a, &stand);
    if (shader_a.spirv != NULL || shader_a.spirv_mod != stand.spirv_mod || shader_a.spirv_gen != stand.spirv_gen)
        return fail("retain kept a borrowed pointer");
    if (shader_a.spirv_mod != 0 || shader_a.spirv_words < 6) return fail("module index");
    stage_identity(&shader_a, &lo, &hi);
    gen = void_shaderlib_generation();
    if (lo != 0 || hi != (gen | 0x80000000u)) return fail("stage identity");
    if (!resolve_stage(&shader_a, &live, &words) || words < 6 || words > 8 || live[0] != 0x07230203u || live[5] != 0x11110000u)
        return fail("resolve before churn");
    memcpy(expect, live, words * 4u);

    memset(&hit, 0, sizeof hit);
    memset(&shader_hit, 0, sizeof shader_hit);
    if (!void_shaderlib_find(0x1111ull, 0, &hit) || hit.kind != VOID_SHADER_HIT) return fail("hit kind");
    d3d_shader_retain_spirv(&shader_hit, &hit);
    if (shader_hit.spirv != NULL || shader_hit.spirv_mod != shader_a.spirv_mod || shader_hit.spirv_gen != shader_a.spirv_gen)
        return fail("hit retain");

    for (uint32_t mod = 1; mod < 50; ++mod) {
        const uint32_t *code = NULL;
        uint32_t n = 0;
        if (!void_shaderlib_spirv(mod, &code, &n) || !code || code[0] != 0x07230203u || n < 6 || code[5] == 0x11110000u)
            return fail("churn");
    }
    if (shader_a.spirv != NULL) return fail("churn stored a pointer");
    calls = (uint32_t)stub_calls;
    handle_a = module_for_shader(&shader_a);
    if (!handle_a || stub_calls != (int)calls + 1 || !same_copy(stub_calls - 1, expect, words)) return fail("module A");
    ptr_a = stub_ptr[stub_calls - 1];
    calls = (uint32_t)stub_calls;
    if (module_for_shader(&shader_a) != handle_a || stub_calls != (int)calls) return fail("module A cache");
    handle_hit = module_for_shader(&shader_hit);
    if (handle_hit != handle_a || stub_calls != (int)calls) return fail("dedup");

    memset(&rep, 0, sizeof rep);
    void_shaderlib_representative(&rep);
    memset(&immortal, 0, sizeof immortal);
    d3d_shader_retain_spirv(&immortal, &rep);
    if (immortal.spirv_mod != 0xffffffffu || immortal.spirv != rep.spirv || !immortal.spirv) return fail("immortal retain");
    calls = (uint32_t)stub_calls;
    handle_imm = module_for_shader(&immortal);
    if (!handle_imm || stub_calls != (int)calls + 1 || !same_copy(stub_calls - 1, rep.spirv, rep.spirv_words))
        return fail("representative module");
    memset(&present, 0, sizeof present);
    present.spirv = present_spv;
    present.spirv_words = 5;
    present.spirv_mod = 0xffffffffu;
    calls = (uint32_t)stub_calls;
    handle_present = module_for_shader(&present);
    if (!handle_present || handle_present == handle_imm || handle_present == handle_a || stub_calls != (int)calls + 1)
        return fail("present module");
    if (!same_copy(stub_calls - 1, present_spv, 5)) return fail("present bytes");
    calls = (uint32_t)stub_calls;
    if (module_for_shader(&immortal) != handle_imm || module_for_shader(&present) != handle_present || stub_calls != (int)calls)
        return fail("immortal cache");

    for (uint32_t mod = 1; mod < 50; ++mod) {
        const uint32_t *code = NULL;
        uint32_t n = 0;
        if (!void_shaderlib_spirv(mod, &code, &n) || !code) return fail("second churn");
        if (code == ptr_a) {
            reuse_mod = mod;
            break;
        }
    }
    if (!same_copy(0, expect, words)) return fail("copy changed after reuse");
    memset(&shader_b, 0, sizeof shader_b);
    shader_b.spirv_mod = reuse_mod ? reuse_mod : 49u;
    shader_b.spirv_gen = gen;
    shader_b.spirv = NULL;
    shader_b.spirv_words = 6;
    calls = (uint32_t)stub_calls;
    handle_b = module_for_shader(&shader_b);
    if (!handle_b || handle_b == handle_a || stub_calls != (int)calls + 1) return fail("module B");
    if (stub_n[stub_calls - 1] >= 6 && stub_copy[stub_calls - 1][5] == expect[5]) return fail("module B bytes");
    if (reuse_mod && stub_ptr[stub_calls - 1] == ptr_a) saw_reuse = 1;
    if (!saw_reuse) return fail("allocator did not reuse shader A's buffer");
    if (module_for_shader(&shader_a) != handle_a) return fail("A aliased B");
    if (!same_copy(0, expect, words)) return fail("A copy aliased B");

    memset(&shader_c, 0, sizeof shader_c);
    shader_c.spirv_mod = 2;
    shader_c.spirv_gen = gen;
    shader_c.spirv = NULL;
    calls = (uint32_t)stub_calls;
    void_shaderlib_close();
    if (module_for_shader(&shader_a) != handle_a || stub_calls != (int)calls) return fail("closed A dereferenced");
    if (module_for_shader(&shader_c) != VK_NULL_HANDLE || stub_calls != (int)calls) return fail("closed C created");
    if (module_for_shader(&immortal) != handle_imm || module_for_shader(&present) != handle_present) return fail("immortal after close");
    if (void_shaderlib_open(argv[1]) != 0) return fail("reopen");
    if (void_shaderlib_generation() == gen) return fail("generation stuck");
    memset(&stand, 0, sizeof stand);
    memset(&shader_new, 0, sizeof shader_new);
    if (!void_shaderlib_find(0, 1, &stand)) return fail("reopen find");
    d3d_shader_retain_spirv(&shader_new, &stand);
    if (shader_new.spirv != NULL || shader_new.spirv_mod != 0 || shader_new.spirv_gen == gen) return fail("new generation retain");
    calls = (uint32_t)stub_calls;
    handle_new = module_for_shader(&shader_new);
    if (!handle_new || handle_new == handle_a || stub_calls != (int)calls + 1) return fail("new generation aliased");
    if (!same_copy(stub_calls - 1, expect, words)) return fail("new generation bytes");
    calls = (uint32_t)stub_calls;
    if (module_for_shader(&shader_a) != handle_a || stub_calls != (int)calls) return fail("old generation touched");
    if (resolve_stage(&shader_a, &live, &words) != 0) return fail("old generation resolved");
    printf("PASS shader object lifetime reuse=%d\n", saw_reuse);
    void_shaderlib_close();
    return 0;
}
