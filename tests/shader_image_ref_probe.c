/* Reads Python-written VISR records and checks the header helpers.
 * Compile this translation unit alone. It includes only void_shader_image_ref.h.
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include "void_shader_image_ref.h"

static int fail(const char *msg)
{
    printf("FAIL %s\n", msg);
    return 1;
}

static void put_row(uint8_t *row, uint64_t key, uint32_t program, uint32_t stage)
{
    memcpy(row, &key, 8);
    memcpy(row + 8, &program, 4);
    memcpy(row + 12, &stage, 4);
}

int main(int argc, char **argv)
{
    FILE *in, *out;
    uint8_t rec[28];
    uint8_t bad[16];
    uint8_t buf[32];
    uint8_t rows[48];
    uint8_t written[16];
    int count = 0;
    uint32_t stage, program;
    uint64_t material;
    const uint64_t key_lo = 0x0f88561757213dc8ull;
    const uint64_t key_mid = 0x13d621acdc2f2853ull;
    const uint64_t key_hi = 0xc294f234bcdafae7ull;

    if (argc != 3) return fail("args");
    in = fopen(argv[1], "rb");
    if (!in) return fail("open");
    while (fread(rec, 1, 28, in) == 28) {
        uint32_t expect_stage;
        uint64_t expect_mat;
        uint8_t tiny[15];
        stage = 9;
        material = 0;
        if (!void_shader_image_ref_read(rec, 16, &material, &stage)) return fail("read");
        memcpy(tiny, rec, 15);
        if (void_shader_image_ref_read(tiny, 15, NULL, NULL)) return fail("short");
        memcpy(&expect_stage, rec + 16, 4);
        memcpy(&expect_mat, rec + 20, 8);
        if (stage != expect_stage || material != expect_mat) return fail("fields");
        if (stage > 1u) return fail("stage-range");
        ++count;
    }
    if (fclose(in)) return fail("close");
    if (count != 9) return fail("count");

    memset(bad, 0, sizeof bad);
    bad[0] = 0x44; bad[1] = 0x58; bad[2] = 0x42; bad[3] = 0x43; /* DXBC */
    if (void_shader_image_ref_read(bad, 16, NULL, NULL)) return fail("dxbc");
    bad[0] = 0x00; bad[1] = 0x02; bad[2] = 0xFF; bad[3] = 0xFF; /* ps_2_0 */
    if (void_shader_image_ref_read(bad, 16, NULL, NULL)) return fail("sm");
    bad[0] = 0x43; bad[1] = 0x54; bad[2] = 0x41; bad[3] = 0x42; /* CTAB */
    if (void_shader_image_ref_read(bad, 16, NULL, NULL)) return fail("ctab");
    bad[0] = 0x56; bad[1] = 0x53; bad[2] = 0x54; bad[3] = 0x4B; /* VSTK */
    if (void_shader_image_ref_read(bad, 16, NULL, NULL)) return fail("vstk");
    bad[0] = 0x56; bad[1] = 0x49; bad[2] = 0x53; bad[3] = 0x52;
    bad[4] = 2;
    if (void_shader_image_ref_read(bad, 16, NULL, NULL)) return fail("stage2");
    if (void_shader_image_ref_read(NULL, 16, NULL, NULL)) return fail("null");

    memset(buf, 0xAB, sizeof buf);
    void_shader_image_ref_write(buf + 1, 1u, key_hi);
    stage = 9;
    material = 0;
    if (!void_shader_image_ref_read(buf + 1, 16, &material, &stage)) return fail("unaligned");
    if (stage != 1u || material != key_hi) return fail("unaligned-fields");
    if (buf[0] != 0xAB || buf[17] != 0xAB) return fail("unaligned-spill");

    memset(rows, 0, sizeof rows);
    put_row(rows + 0, key_lo, 54803u, 1u);
    put_row(rows + 16, key_mid, 54804u, 1u);
    put_row(rows + 32, key_hi, 54808u, 1u);
    program = 0xffffffffu;
    if (!void_shader_image_ref_find_material(rows, 3, key_lo, 1u, &program) || program != 54803u)
        return fail("find-lo");
    if (!void_shader_image_ref_find_material(rows, 3, key_mid, 1u, &program) || program != 54804u)
        return fail("find-mid");
    if (!void_shader_image_ref_find_material(rows, 3, key_hi, 1u, &program) || program != 54808u)
        return fail("find-hi");
    program = 0xffffffffu;
    if (void_shader_image_ref_find_material(rows, 3, key_mid, 0u, &program)) return fail("stage-mismatch");
    if (program != 0xffffffffu) return fail("stage-mismatch-write");
    if (void_shader_image_ref_find_material(rows, 3, key_lo + 1u, 1u, &program)) return fail("miss");
    if (void_shader_image_ref_find_material(rows, 3, 1u, 0u, &program)) return fail("miss-low");
    if (void_shader_image_ref_find_material(rows, 3, ~0ull, 1u, &program)) return fail("miss-high");
    if (void_shader_image_ref_find_material(rows, 3, key_lo, 2u, &program)) return fail("find-stage2");
    if (void_shader_image_ref_find_material(NULL, 1u, key_lo, 1u, &program)) return fail("null-rows");
    if (void_shader_image_ref_find_material(NULL, 0u, key_lo, 1u, &program)) return fail("empty");

    void_shader_image_ref_write(written, 1u, key_hi);
    out = fopen(argv[2], "wb");
    if (!out) return fail("write-open");
    if (fwrite(written, 1, 16, out) != 16) return fail("write");
    if (fclose(out)) return fail("write-close");
    printf("PASS\n");
    return 0;
}
