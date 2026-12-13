/* Constant-table bytes for a shader that has none of its own.
 *
 * Stand-in bytecode is a version token and an END token. D3DXCompileShader
 * still has to hand back an ID3DXConstantTable: RendererD3D dereferences the
 * pointer it asked for. A shader that already carries a CTAB comment keeps
 * that comment. Anything else gets a table with no constants. One invented
 * constant is walked by the particle emitter and then rejected ("invalid size"
 * when it spans many registers, "no effect parameter" when the shader itself
 * does not declare that name), and that abort stops the scene loading.
 */
#include <stdint.h>
#include <string.h>
#include "void_shaderlib.h"
#include "void_shader_image_ref.h"

int void_d3dx_ctab_view(const uint8_t *code, uint32_t code_size, uint8_t *scratch, uint32_t scratch_cap,
    const uint8_t **data, uint32_t *size);

static uint32_t rd32(const uint8_t *p)
{
    uint32_t v;
    memcpy(&v, p, 4);
    return v;
}

int void_d3dx_ctab_view(const uint8_t *code, uint32_t code_size, uint8_t *scratch, uint32_t scratch_cap,
    const uint8_t **data, uint32_t *size)
{
    if (data) *data = NULL;
    if (size) *size = 0;
    if (!code || code_size < 8 || !scratch || scratch_cap < 48 || !data || !size) return 0;
    {
        uint64_t mat = 0;
        uint32_t ref_stage = 0;
        if (void_shader_image_ref_read(code, code_size, &mat, &ref_stage)) {
            void_shader_view view;
            uint8_t token[32];
            uint32_t words[12];
            memset(&view, 0, sizeof view);
            view.program = -1;
            void_shaderlib_find(0, mat, &view);
            if (view.program >= 0 && view.material == mat && view.stage == (int)ref_stage) {
                void_shader_token_write(token, mat, (uint32_t)view.program, view.stage);
                if (void_shaderlib_ctab(token, 32, data, size) && *size) return 1;
            }
            /* The nine image slots have no embedded table. An empty table
             * still has to come back: the renderer dereferences it. */
            memset(words, 0, sizeof words);
            words[0] = 28;
            words[1] = 28;
            words[2] = ref_stage ? 0xFFFF0300u : 0xFFFE0300u;
            words[3] = 0;
            words[6] = 40;
            memcpy((uint8_t *)words + 28, "void host", 10);
            memcpy((uint8_t *)words + 40, ref_stage ? "ps_3_0" : "vs_3_0", 7);
            memcpy(scratch, words, 48);
            *data = scratch;
            *size = 48;
            return 1;
        }
    }
    if (void_shader_token_ok(code, code_size)) {
        int stage = 0;
        if (void_shaderlib_ctab(code, code_size, data, size) && *size) return 1;
        void_shader_token_read(code, code_size, NULL, NULL, &stage);
        uint32_t words[12];
        memset(words, 0, sizeof words);
        words[0] = 28;
        words[1] = 28;
        words[2] = stage ? 0xFFFF0300u : 0xFFFE0300u;
        words[3] = 0;
        words[6] = 40;
        memcpy((uint8_t *)words + 28, "void host", 10);
        memcpy((uint8_t *)words + 40, stage ? "ps_3_0" : "vs_3_0", 7);
        memcpy(scratch, words, 48);
        *data = scratch;
        *size = 48;
        return 1;
    }
    uint32_t version = rd32(code);
    uint32_t type = version >> 16, major = (version >> 8) & 255u;
    if (!((type == 0xFFFEu || type == 0xFFFFu) && major >= 1 && major <= 3)) return 0;
    for (uint32_t p = 4; p + 4 <= code_size;) {
        uint32_t token = rd32(code + p);
        if (token == 0x0000FFFFu) break;
        if ((token & 0xFFFFu) != 0xFFFEu) break;
        uint32_t len = (token >> 16) & 0x7FFFu;
        if (len < 1 || p + 4u + 4u * len > code_size) break;
        if (rd32(code + p + 4) == 0x42415443u && len > 1) {
            *data = code + p + 8;
            *size = 4u * (len - 1u);
            return 1;
        }
        p += 4u + 4u * len;
    }
    uint32_t words[12];
    memset(words, 0, sizeof words);
    words[0] = 28;             /* header bytes */
    words[1] = 28;             /* creator */
    words[2] = version;
    words[3] = 0;              /* no constants */
    words[6] = 40;             /* target */
    memcpy((uint8_t *)words + 28, "void host", 10);
    memcpy((uint8_t *)words + 40, type == 0xFFFFu ? "ps_3_0" : "vs_3_0", 7);
    memcpy(scratch, words, 48);
    *data = scratch;
    *size = 48;
    return 1;
}
