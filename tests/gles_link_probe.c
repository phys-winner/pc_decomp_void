/* Link real GLES stages on a surfaceless ES 3.2 context.
 * argv: vs-path ps-path OK|FAIL, repeated. */
#define GL_GLEXT_PROTOTYPES
#include <EGL/egl.h>
#include <GLES3/gl32.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char *load(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); exit(2); }
    if (fseek(f, 0, SEEK_END) != 0) { perror(path); exit(2); }
    long n = ftell(f);
    if (n < 0) { perror(path); exit(2); }
    rewind(f);
    char *b = malloc((size_t)n + 1);
    if (!b || fread(b, 1, (size_t)n, f) != (size_t)n) { perror("read"); exit(2); }
    b[n] = 0;
    fclose(f);
    return b;
}

static int link_pair(const char *vs_src, const char *ps_src, char *log, size_t log_cap) {
    GLuint vs = glCreateShader(GL_VERTEX_SHADER);
    GLuint ps = glCreateShader(GL_FRAGMENT_SHADER);
    glShaderSource(vs, 1, &vs_src, NULL);
    glShaderSource(ps, 1, &ps_src, NULL);
    glCompileShader(vs);
    glCompileShader(ps);
    GLint vok = 0, pok = 0;
    glGetShaderiv(vs, GL_COMPILE_STATUS, &vok);
    glGetShaderiv(ps, GL_COMPILE_STATUS, &pok);
    log[0] = 0;
    if (!vok || !pok) {
        glGetShaderInfoLog(vs, (GLsizei)log_cap / 2, NULL, log);
        size_t used = strlen(log);
        glGetShaderInfoLog(ps, (GLsizei)(log_cap - used - 1), NULL, log + used);
        glDeleteShader(vs);
        glDeleteShader(ps);
        return 0;
    }
    GLuint p = glCreateProgram();
    glAttachShader(p, vs);
    glAttachShader(p, ps);
    glLinkProgram(p);
    GLint ok = 0;
    glGetProgramiv(p, GL_LINK_STATUS, &ok);
    glGetProgramInfoLog(p, (GLsizei)log_cap, NULL, log);
    glDeleteProgram(p);
    glDeleteShader(vs);
    glDeleteShader(ps);
    return ok;
}

int main(int argc, char **argv) {
    EGLDisplay dpy = eglGetDisplay(EGL_DEFAULT_DISPLAY);
    if (dpy == EGL_NO_DISPLAY || !eglInitialize(dpy, NULL, NULL)) {
        printf("egl init failed\n");
        return 1;
    }
    EGLint cfg_attr[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
        EGL_NONE
    };
    EGLConfig cfg;
    EGLint ncfg = 0;
    if (!eglChooseConfig(dpy, cfg_attr, &cfg, 1, &ncfg) || !ncfg) {
        printf("no config\n");
        return 1;
    }
    eglBindAPI(EGL_OPENGL_ES_API);
    EGLint ctx_attr[] = { EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 2, EGL_NONE };
    EGLContext ctx = eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, ctx_attr);
    if (!ctx) {
        EGLint ctx3[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
        ctx = eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, ctx3);
    }
    EGLint pb[] = { EGL_WIDTH, 16, EGL_HEIGHT, 16, EGL_NONE };
    EGLSurface surf = eglCreatePbufferSurface(dpy, cfg, pb);
    if (!ctx || !surf || !eglMakeCurrent(dpy, surf, surf, ctx)) {
        printf("context failed %x\n", eglGetError());
        return 1;
    }
    printf("renderer %s\nversion %s\n", glGetString(GL_RENDERER), glGetString(GL_VERSION));
    if (argc < 4 || (argc - 1) % 3) return 2;
    int failed = 0;
    for (int i = 1; i < argc; i += 3) {
        char *vs = load(argv[i]);
        char *ps = load(argv[i + 1]);
        int want = strcmp(argv[i + 2], "OK") == 0;
        char log[4096];
        int ok = link_pair(vs, ps, log, sizeof log);
        int pass = ok == want;
        printf("%s %s + %s -> %s\n%s", pass ? "PASS" : "FAIL", argv[i], argv[i + 1], ok ? "OK" : "FAIL", log);
        if (!pass) failed = 1;
        free(vs);
        free(ps);
    }
    return failed;
}
