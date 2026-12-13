#include "void_shaderlib.h"
#include <EGL/egl.h>
#include <GLES3/gl31.h>
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    char *source;
    void_reflect reflect;
    uint32_t missing_bgra_inputs;
} d3d_shader;

static int warnings;
void void_log(const char *fmt, ...) {
    if (strstr(fmt, "D3DCOLOR input")) ++warnings;
}
#include "variant.inc"

static void check_missing_input(void) {
    d3d_shader vs = {0};
    vs.source = "#version 310 es\nprecision highp float;\nin vec4 vs_v10;\nvoid main(){gl_Position=vs_v10;}\n";
    vs.reflect.attribute_count = 2;
    strcpy(vs.reflect.attributes[0].name, "vs_v1");
    strcpy(vs.reflect.attributes[1].name, "vs_v10");
    for (int i = 0; i < 2; ++i) {
        char *variant = vertex_source(&vs, 3);
        assert(variant && strstr(variant, "precision highp float;\nin vec4 vs_v10;\nvec4 void_bgra1"));
        assert(!strstr(variant, "#define vs_v1 ") && strstr(variant, "#define vs_v10 "));
        free(variant);
    }
    assert(warnings == 1);
}

static GLuint compile_stage(GLenum type, const char *source) {
    GLuint shader = glCreateShader(type);
    glShaderSource(shader, 1, &source, NULL);
    glCompileShader(shader);
    GLint ok;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[4096];
        glGetShaderInfoLog(shader, sizeof log, NULL, log);
        fprintf(stderr, "%s\n", log);
        exit(1);
    }
    return shader;
}

static void capture(const char *source, const void_reflect *reflect, int index, float result[4]) {
    const int skin = index == 38 || index == 14582;
    const char *varying = skin ? "gl_Position" : "io_10_0";
    GLuint vs = compile_stage(GL_VERTEX_SHADER, source);
    GLuint fs = compile_stage(GL_FRAGMENT_SHADER,
        "#version 310 es\nprecision highp float;out vec4 c;void main(){c=vec4(0);}");
    GLuint program = glCreateProgram();
    glAttachShader(program, vs);
    glAttachShader(program, fs);
    for (int i = 0; i < reflect->attribute_count; ++i)
        glBindAttribLocation(program, i, reflect->attributes[i].name);
    glTransformFeedbackVaryings(program, 1, &varying, GL_INTERLEAVED_ATTRIBS);
    glLinkProgram(program);
    GLint ok;
    glGetProgramiv(program, GL_LINK_STATUS, &ok);
    assert(ok);
    glUseProgram(program);
    if (skin) {
        float registers[256][4] = {0};
        for (int i = 0; i < 100; ++i) {
            registers[2*i][3] = 1;
            registers[2*i+1][0] = (float)i / 2;
        }
        for (int i = 0; i < 4; ++i) registers[200+i][i] = 1;
        for (int i = 0; i < 3; ++i) registers[index == 38 ? 216 : 211][i] = 1;
        glUniform4fv(glGetUniformLocation(program, "vs_uniforms_vec4"), index == 38 ? 219 : 256, registers[0]);
        glUniform1f(glGetUniformLocation(program, "vpFlip"), 1);
    }
    unsigned char vertex[] = {99, 1, 3, 7, 0, 0, 255, 0, 201, 49, 17, 255};
    GLuint vao, input, output;
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    glGenBuffers(1, &input);
    glBindBuffer(GL_ARRAY_BUFFER, input);
    glBufferData(GL_ARRAY_BUFFER, sizeof vertex, vertex, GL_STATIC_DRAW);
    for (int i = 0; i < reflect->attribute_count; ++i) {
        int usage = reflect->attributes[i].usage;
        if (usage != 1 && usage != 2 && usage != 10) continue;
        size_t offset = usage == 2 ? 0 : usage == 1 ? 4 : 8;
        glVertexAttribPointer(i, 4, GL_UNSIGNED_BYTE, usage != 2, sizeof vertex, (void *)offset);
        glEnableVertexAttribArray(i);
    }
    glGenBuffers(1, &output);
    glBindBuffer(GL_TRANSFORM_FEEDBACK_BUFFER, output);
    glBufferData(GL_TRANSFORM_FEEDBACK_BUFFER, 16, NULL, GL_STREAM_READ);
    glBindBufferBase(GL_TRANSFORM_FEEDBACK_BUFFER, 0, output);
    glBeginTransformFeedback(GL_POINTS);
    glDrawArrays(GL_POINTS, 0, 1);
    glEndTransformFeedback();
    const float *mapped = glMapBufferRange(GL_TRANSFORM_FEEDBACK_BUFFER, 0, 16, GL_MAP_READ_BIT);
    assert(mapped);
    memcpy(result, mapped, 16);
    assert(glUnmapBuffer(GL_TRANSFORM_FEEDBACK_BUFFER) && glGetError() == GL_NO_ERROR);
    glDeleteBuffers(1, &input);
    glDeleteBuffers(1, &output);
    glDeleteVertexArrays(1, &vao);
    glDeleteProgram(program);
    glDeleteShader(vs);
    glDeleteShader(fs);
}

static void check_program(int index, int skin) {
    uint8_t token[32];
    void_shader_view view;
    void_shader_token_write(token, void_shaderlib_program_material(index), index, 0);
    assert(void_shaderlib_find_bytecode(token, sizeof token, &view) && view.program == index);
    d3d_shader vs = { .source = (char *)view.glsl, .reflect = view.reflect };
    unsigned mask = 0;
    for (int i = 0; i < vs.reflect.attribute_count; ++i)
        if (vs.reflect.attributes[i].usage == (skin ? 1 : 10)) mask |= 1u << i;
    assert(mask);
    char *variant = vertex_source(&vs, mask);
    float corrected[4], plain[4];
    capture(variant, &vs.reflect, index, corrected);
    capture(vs.source, &vs.reflect, index, plain);
    free(variant);
    if (skin) {
        assert(corrected[0] == 99 && plain[0] == 3);
    } else {
        char file[32];
        snprintf(file, sizeof file, "%d.glsl", index);
        FILE *f = fopen(file, "rb");
        assert(f && !fseek(f, 0, SEEK_END));
        long len = ftell(f);
        rewind(f);
        char *legacy = malloc(len);
        assert(legacy && fread(legacy, 1, len, f) == (size_t)len);
        fclose(f);
        float previous[4];
        capture(legacy, &vs.reflect, index, previous);
        free(legacy);
        /* These programs only write RGB. Compare every defined COLOR output. */
        assert(!memcmp(corrected, previous, 3 * sizeof(float)));
        assert(fabsf(corrected[0] - 17.f/255) < 1e-6f && fabsf(plain[0] - 201.f/255) < 1e-6f);
    }
    printf("PASS program %d: %s\n", index, skin ? "D3DCOLOR weight selects bone 99; plain selects 3"
        : "all RGB components match the legacy COLOR shader; plain differs");
}

int main(int argc, char **argv) {
    assert(argc >= 3 && !void_shaderlib_open(argv[1]));
    check_missing_input();
    EGLDisplay display = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    assert(eglInitialize(display, NULL, NULL));
    EGLConfig cfg;
    EGLint count;
    EGLint attr[] = {EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_NONE};
    assert(eglChooseConfig(display, attr, &cfg, 1, &count) && count);
    EGLint pixel[] = {EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE};
    EGLSurface surface = eglCreatePbufferSurface(display, cfg, pixel);
    EGLint version[] = {EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};
    EGLContext ctx = eglCreateContext(display, cfg, EGL_NO_CONTEXT, version);
    assert(eglMakeCurrent(display, surface, surface, ctx));
    glEnable(GL_RASTERIZER_DISCARD);
    check_program(38, 1);
    check_program(14582, 1);
    for (int i = 2; i < argc; ++i) check_program(atoi(argv[i]), 0);
    assert(warnings == 1);
    puts("PASS missing input logs once, retains valid input, vs_v1 does not match vs_v10");
    return 0;
}
