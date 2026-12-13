from pathlib import Path
import re, subprocess, sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))
from build_x86_incremental import compiler_environment
from test_gles_language import load_library

def main():
    src = (ROOT / 'android/host/d3d9_shader.c').read_text()
    helper = src[src.index('char *d3d_gles_varying_names('):src.index('\nGLuint d3d_shader_compile_source(')]
    out = ROOT / 'build/fx2-interface-test'
    out.mkdir(parents=True, exist_ok=True)
    code = '#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n' + helper + r'''
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "rb"); if (!f) return 3;
    fseek(f, 0, SEEK_END); long n = ftell(f); rewind(f);
    char *s = malloc((size_t)n + 1); if (!s || fread(s, 1, (size_t)n, f) != (size_t)n) return 4;
    s[n] = 0; fclose(f); char *v = d3d_gles_varying_names(s); if (!v) return 5;
    fputs(v, stdout); free(v); free(s); return 0;
}
'''
    (out / 'probe.c').write_text(code)
    cc, env, _ = compiler_environment()
    p = subprocess.run([str(cc), '/nologo', '/std:c11', str(out/'probe.c'), '/Fe'+str(out/'probe.exe'), '/Fo'+str(out)+'\\'], env=env, capture_output=True, text=True)
    if p.returncode: raise SystemExit(p.stdout + p.stderr)
    ff_vs, ff_ps, film, prog_vs = load_library()
    copy_ps = '#version 310 es\nprecision highp float;\nin highp vec4 io_5_0;\nlayout(location = 0) out highp vec4 color;\nvoid main() { color = io_5_0; }\n'
    pairs = [(ff_vs, copy_ps), (prog_vs, copy_ps), (ff_vs, ff_ps), (prog_vs, film)]
    def normalize(s):
        path = out/'input.glsl'; path.write_text(s, encoding='utf-8', newline='\n')
        return subprocess.check_output([str(out/'probe.exe'), str(path)]).decode().replace('\r\n','\n')
    def decls(s, direction):
        return set(re.findall(r'(?m)^\s*'+direction+r'\s+(?:highp\s+)?vec4\s+(io_\d+_\d+)\s*;', s))
    for vs, ps in pairs:
        v, p = normalize(vs), normalize(ps)
        if re.search(r'layout\(location\s*=\s*\d+\)\s+(?:in|out)\s+(?:highp\s+)?vec4\s+io_', v+'\n'+p): raise SystemExit('varying location remains')
        if not (decls(v,'out') & decls(p,'in')): raise SystemExit('no matching semantic')
        for name in decls(p,'in') & decls(v,'out'):
            if not re.search(r'\b'+re.escape(name)+r'\s*;',v) or not re.search(r'\b'+re.escape(name)+r'\s*;',p): raise SystemExit('semantic missing')
    fixed = normalize(ff_vs); fragment = normalize(copy_ps)
    assert 'layout(location = 0) in vec4 in_position;' in fixed
    assert 'layout(location = 0) out highp vec4 color;' in fragment
    assert 'out vec4 io_5_0;' in fixed and 'in highp vec4 io_5_0;' in fragment
    assert 'precision highp float;' in fixed
    print('PASS: production GLES normalization aligns fixed/programmed varyings by name and preserves attribute/output locations')
if __name__ == '__main__': main()
