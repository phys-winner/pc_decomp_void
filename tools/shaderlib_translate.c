/* Offline bytecode to GLSL ES. Not linked into the game. */
#define MOJOSHADER_NO_VERSION_INCLUDE
#include "mojoshader.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char fill_line[] =
    "const highp vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n";

static const char builtin_ps[] =
    "#version 310 es\n"
    "precision highp float;\n"
    "const highp vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
    "layout(location = 0) out vec4 o;\n"
    "void main() { o = void_fill; }\n";

static const char builtin_vs[] =
    "#version 310 es\n"
    "precision highp float;\n"
    "const highp vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
    "void main() { gl_Position = vec4(void_fill.x - void_fill.x, 0.0, 0.0, 1.0); }\n";

static char *with_fill(const char *src)
{
    size_t n = strlen(src), m = sizeof fill_line - 1;
    const char *nl = strchr(src, '\n');
    size_t head = nl ? (size_t)(nl - src + 1) : 0;
    char *out = (char *)malloc(n + m + 1);
    if (!out) return NULL;
    if (head) {
        memcpy(out, src, head);
        memcpy(out + head, fill_line, m);
        memcpy(out + head + m, src + head, n - head + 1);
    } else {
        memcpy(out, fill_line, m);
        memcpy(out + m, src, n + 1);
    }
    return out;
}

static uint8_t *with_synthetic_ctab(const uint8_t *code, uint32_t size, int pixel, uint32_t *out_size)
{
    uint32_t regs = pixel ? 224u : 256u;
    uint8_t blob[128];
    memset(blob, 0, sizeof blob);
    uint32_t *w = (uint32_t *)blob;
    const char *target = pixel ? "ps_3_0" : "vs_3_0";
    w[0] = 28; w[1] = 80; w[2] = *(const uint32_t *)code; w[3] = 1; w[4] = 28; w[5] = 0; w[6] = 96;
    w[7] = 72; w[8] = 2u; w[9] = regs; w[10] = 48; w[11] = 0;
    w[12] = 1u | (3u << 16); w[13] = 1u | (4u << 16); w[14] = regs; w[15] = 0;
    memcpy(blob + 72, "void_c", 7);
    memcpy(blob + 80, "void host", 10);
    memcpy(blob + 96, target, 7);
    uint32_t data_dwords = 104 / 4;
    uint32_t comment_dwords = 1 + data_dwords;
    *out_size = size + 4 * (1 + comment_dwords);
    uint8_t *out = (uint8_t *)malloc(*out_size);
    if (!out) return NULL;
    memcpy(out, code, 4);
    uint32_t token = 0xFFFEu | (comment_dwords << 16);
    uint32_t fourcc = (uint32_t)'C' | ((uint32_t)'T' << 8) | ((uint32_t)'A' << 16) | ((uint32_t)'B' << 24);
    memcpy(out + 4, &token, 4);
    memcpy(out + 8, &fourcc, 4);
    memcpy(out + 12, blob, 104);
    memcpy(out + 12 + 104, code + 4, size - 4);
    return out;
}

typedef struct {
    uint8_t *p;
    size_t n, cap;
} buf_t;

static int bpush(buf_t *b, const void *src, size_t n)
{
    if (b->n + n > b->cap) {
        size_t c = b->cap ? b->cap * 2 : 256;
        while (c < b->n + n) c *= 2;
        uint8_t *q = (uint8_t *)realloc(b->p, c);
        if (!q) return 0;
        b->p = q;
        b->cap = c;
    }
    if (n) memcpy(b->p + b->n, src, n);
    b->n += n;
    return 1;
}

static void push_name(buf_t *b, const char *name)
{
    size_t n = name ? strlen(name) : 0;
    if (n > 63) n = 63;
    uint8_t len = (uint8_t)n;
    bpush(b, &len, 1);
    if (n) bpush(b, name, n);
}

static int write_reflect(const char *path, const MOJOSHADER_parseData *pd)
{
    buf_t b = {0};
    int nu = pd && pd->uniform_count > 0 ? pd->uniform_count : 0;
    int na = pd && pd->attribute_count > 0 ? pd->attribute_count : 0;
    int ns = pd && pd->sampler_count > 0 ? pd->sampler_count : 0;
    if (nu > 65535) nu = 65535;
    if (na > 65535) na = 65535;
    if (ns > 65535) ns = 65535;
    uint16_t counts[3] = {(uint16_t)nu, (uint16_t)na, (uint16_t)ns};
    if (!bpush(&b, counts, 6)) { free(b.p); return 0; }
    for (int i = 0; i < nu; ++i) {
        int32_t row[4] = {(int32_t)pd->uniforms[i].type, pd->uniforms[i].index,
            pd->uniforms[i].array_count, pd->uniforms[i].constant};
        if (!bpush(&b, row, sizeof row)) { free(b.p); return 0; }
    }
    for (int i = 0; i < na; ++i) {
        int32_t usage = (int32_t)pd->attributes[i].usage;
        int32_t index = pd->attributes[i].index;
        if (!bpush(&b, &usage, 4) || !bpush(&b, &index, 4)) { free(b.p); return 0; }
        push_name(&b, pd->attributes[i].name);
    }
    for (int i = 0; i < ns; ++i) {
        int32_t type = (int32_t)pd->samplers[i].type;
        int32_t index = pd->samplers[i].index;
        if (!bpush(&b, &type, 4) || !bpush(&b, &index, 4)) { free(b.p); return 0; }
        push_name(&b, pd->samplers[i].name);
    }
    FILE *f = fopen(path, "wb");
    int ok = f && fwrite(b.p, 1, b.n, f) == b.n;
    if (f) fclose(f);
    free(b.p);
    return ok;
}

static const MOJOSHADER_parseData *parse_code(const uint8_t *code, uint32_t size, int pixel,
    const MOJOSHADER_swizzle *swiz, unsigned nswiz, uint8_t **synth)
{
    const MOJOSHADER_parseData *pd = MOJOSHADER_parse("glsles3", "main", code, size, swiz, nswiz,
        NULL, 0, NULL, NULL, NULL);
    if (pd && !pd->error_count && pd->output) return pd;
    if (pd) MOJOSHADER_freeParseData(pd);
    if (!synth || *synth || size < 8) return NULL;
    uint32_t n = 0;
    *synth = with_synthetic_ctab(code, size, pixel, &n);
    if (!*synth) return NULL;
    return MOJOSHADER_parse("glsles3", "main", *synth, n, swiz, nswiz, NULL, 0, NULL, NULL, NULL);
}

static void sibling(char *out, size_t cap, const char *bin, const char *ext)
{
    snprintf(out, cap, "%s", bin);
    char *dot = strrchr(out, '.');
    if (!dot || strchr(dot, '\\') || strchr(dot, '/')) dot = out + strlen(out);
    snprintf(dot, cap - (size_t)(dot - out), "%s", ext);
}

static int exists(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    fclose(f);
    return 1;
}

static int write_fallback(const char *glsl_path, const char *refl_path, const char *meta, int stage)
{
    FILE *g = fopen(glsl_path, "wb");
    int ok = g && fputs(stage ? builtin_ps : builtin_vs, g) >= 0;
    if (g) fclose(g);
    uint8_t zeros[6] = {0};
    FILE *r = fopen(refl_path, "wb");
    ok = ok && r && fwrite(zeros, 1, 6, r) == 6;
    if (r) fclose(r);
    FILE *m = fopen(meta, "wb");
    ok = ok && m && fprintf(m, "stage=%d\nok=0\nswizzle=0\n", stage) > 0;
    if (m) fclose(m);
    return ok;
}

static int glsl_current(const char *path)
{
    FILE *f = fopen(path, "rb");
    char buf[480];
    size_t n;
    if (!f) return 0;
    n = fread(buf, 1, sizeof buf - 1, f);
    fclose(f);
    buf[n] = 0;
    return strstr(buf, "const highp vec4 void_fill") != NULL;
}

static int is_token_shader(const uint8_t *code, long sz)
{
    uint32_t version = 0, end = 0, kind, major;
    if (sz < 8 || (sz % 4) != 0) return 0;
    memcpy(&version, code, 4);
    memcpy(&end, code + sz - 4, 4);
    kind = version >> 16;
    major = (version >> 8) & 255u;
    return (kind == 0xFFFEu || kind == 0xFFFFu) && major >= 1u && major <= 3u && end == 0x0000FFFFu;
}

/* fxc listings stored as the cache blob. Assemble them back to tokens before
 * the GLSL parse. The assembled tokens are the bytecode the library keeps. */
static int assemble_listing(const uint8_t *code, long sz, uint8_t **out, uint32_t *out_n, const char *path)
{
    const MOJOSHADER_parseData *ad;
    if (is_token_shader(code, sz)) return 0;
    /* Listings are stored with the C string's trailing NUL. The assembler
     * rejects that byte as a bad character. */
    while (sz > 0 && code[sz - 1] == 0) --sz;
    ad = MOJOSHADER_assemble(NULL, (const char *)code, (unsigned)sz,
        NULL, 0, NULL, 0, NULL, 0, NULL, NULL, NULL, NULL, NULL);
    if (!ad || ad->error_count || !ad->output || ad->output_len < 8 || (ad->output_len % 4) != 0 ||
        !is_token_shader((const uint8_t *)ad->output, (long)ad->output_len)) {
        if (ad && ad->error_count)
            fprintf(stderr, "assemble %s: %s\n", path, ad->errors[0].error);
        if (ad) MOJOSHADER_freeParseData(ad);
        return -1;
    }
    *out_n = ad->output_len;
    *out = (uint8_t *)malloc(*out_n);
    if (!*out) { MOJOSHADER_freeParseData(ad); return -1; }
    memcpy(*out, ad->output, *out_n);
    MOJOSHADER_freeParseData(ad);
    return 1;
}

static int translate_file(const char *binpath)
{
    char meta[1200], glsl_path[1200], refl_path[1200], swz_path[1200], tok_path[1200];
    sibling(meta, sizeof meta, binpath, ".meta");
    sibling(glsl_path, sizeof glsl_path, binpath, ".glsl");
    sibling(refl_path, sizeof refl_path, binpath, ".refl");
    sibling(swz_path, sizeof swz_path, binpath, ".swz");
    sibling(tok_path, sizeof tok_path, binpath, ".tok");
    if (exists(meta) && exists(glsl_path) && exists(refl_path) && glsl_current(glsl_path)) {
        FILE *meta_file = fopen(meta, "rb");
        char meta_buf[80];
        size_t meta_n = meta_file ? fread(meta_buf, 1, sizeof meta_buf - 1, meta_file) : 0;
        if (meta_file) fclose(meta_file);
        meta_buf[meta_n] = 0;
        if (strstr(meta_buf, "ok=1")) return 1;
    }

    FILE *f = fopen(binpath, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 0; }
    long sz = ftell(f);
    if (sz < 8 || sz > 0x400000) {
        fclose(f);
        return write_fallback(glsl_path, refl_path, meta, 1);
    }
    if (fseek(f, 0, SEEK_SET) != 0) { fclose(f); return 0; }
    uint8_t *code = (uint8_t *)malloc((size_t)sz);
    if (!code || fread(code, 1, (size_t)sz, f) != (size_t)sz) { free(code); fclose(f); return 0; }
    fclose(f);

    uint8_t *assembled = NULL;
    uint32_t assembled_n = 0;
    int assembled_kind = assemble_listing(code, sz, &assembled, &assembled_n, binpath);
    if (assembled_kind < 0) {
        free(code);
        return write_fallback(glsl_path, refl_path, meta, 0);
    }
    const uint8_t *use = assembled_kind ? assembled : code;
    uint32_t use_n = assembled_kind ? assembled_n : (uint32_t)sz;
    if (assembled_kind) {
        FILE *tok = fopen(tok_path, "wb");
        int wrote_tok = tok && fwrite(assembled, 1, assembled_n, tok) == assembled_n;
        if (tok) fclose(tok);
        if (!wrote_tok) { free(assembled); free(code); return 0; }
    }

    uint32_t ver = 0;
    memcpy(&ver, use, 4);
    int pixel = (ver >> 16) == 0xFFFFu;
    uint8_t *synth = NULL;
    const MOJOSHADER_parseData *pd = parse_code(use, use_n, pixel, NULL, 0, &synth);
    int ok = pd && !pd->error_count && pd->output;
    int stage = pixel ? 1 : 0;
    if (ok && pd->shader_type == MOJOSHADER_TYPE_VERTEX) stage = 0;
    if (ok && pd->shader_type == MOJOSHADER_TYPE_PIXEL) stage = 1;

    char *glsl = ok ? with_fill(pd->output) : NULL;
    char *swz = NULL;
    int have_swz = 0;
    if (ok && stage == 0 && pd->attribute_count > 0) {
        MOJOSHADER_swizzle swiz[16];
        unsigned n = 0;
        for (int i = 0; i < pd->attribute_count && n < 16; ++i) {
            if (pd->attributes[i].usage != MOJOSHADER_USAGE_COLOR) continue;
            swiz[n].usage = MOJOSHADER_USAGE_COLOR;
            swiz[n].index = pd->attributes[i].index;
            swiz[n].swizzles[0] = 2;
            swiz[n].swizzles[1] = 1;
            swiz[n].swizzles[2] = 0;
            swiz[n].swizzles[3] = 3;
            ++n;
        }
        if (n) {
            const uint8_t *bytes = synth ? synth : use;
            uint32_t syn_size = use_n + 4u * (1u + 1u + 104u / 4u);
            const MOJOSHADER_parseData *pd2 = MOJOSHADER_parse("glsles3", "main", bytes,
                synth ? syn_size : use_n, swiz, n, NULL, 0, NULL, NULL, NULL);
            if (pd2 && !pd2->error_count && pd2->output) {
                swz = with_fill(pd2->output);
                have_swz = swz != NULL;
            }
            if (pd2) MOJOSHADER_freeParseData(pd2);
        }
    }

    const char *text = glsl ? glsl : (stage ? builtin_ps : builtin_vs);
    FILE *g = fopen(glsl_path, "wb");
    int wrote = g && fputs(text, g) >= 0;
    if (g) fclose(g);
    if (have_swz) {
        FILE *s = fopen(swz_path, "wb");
        if (!s || fputs(swz, s) < 0) have_swz = 0;
        if (s) fclose(s);
    } else {
        remove(swz_path);
    }
    if (!write_reflect(refl_path, ok ? pd : NULL)) wrote = 0;
    FILE *m = fopen(meta, "wb");
    if (!m || fprintf(m, "stage=%d\nok=%d\nswizzle=%d\n", stage, ok && glsl ? 1 : 0, have_swz) < 0) wrote = 0;
    if (m) fclose(m);

    if (pd) MOJOSHADER_freeParseData(pd);
    free(synth);
    free(glsl);
    free(swz);
    free(assembled);
    free(code);
    return wrote;
}

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: shaderlib_translate list.txt\n");
        return 2;
    }
    FILE *list = fopen(argv[1], "rb");
    if (!list) {
        fprintf(stderr, "cannot open %s\n", argv[1]);
        return 2;
    }
    char path[1200];
    unsigned done = 0, failed = 0;
    while (fgets(path, sizeof path, list)) {
        path[strcspn(path, "\r\n")] = 0;
        if (!path[0]) continue;
        if (!translate_file(path)) ++failed;
        ++done;
        if (done % 500 == 0) {
            fprintf(stderr, "translated %u failed %u\n", done, failed);
            fflush(stderr);
        }
    }
    fclose(list);
    fprintf(stderr, "translated %u failed %u\n", done, failed);
    return 0;
}
