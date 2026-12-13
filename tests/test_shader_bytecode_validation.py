"""Exercise the production guest shader walker and stage gate on bounded memory."""
from pathlib import Path
import subprocess, sys, tempfile
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from build_x86_incremental import compiler_environment
source = (ROOT / 'android/host/d3d9_shader.c').read_text(encoding='utf8')
helpers = source[source.index('static unsigned sm23_min_operands('):source.index('static void_com_class')]
tokens = (ROOT / 'android/host/void_shaderlib.c').read_text(encoding='utf8')
tokens = tokens[tokens.index('int void_shader_token_ok('):tokens.index('int void_shaderlib_native(')]
probe = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>
#include "void_shader_image_ref.h"
#include "void_cover.h"
static unsigned char mem[4 * 1024 * 1024 + 128];
static uint32_t limit;
#define GPTR(x) (mem + (x))
#define MEM32(x) (*(uint32_t *)(mem + (x)))
static int void_vm_readable(uint32_t p, uint32_t n) { return p <= limit && n <= limit - p; }
static int void_shader_is_builtin_bc(const void *p, uint32_t n) {
 static const unsigned char code[8] = {0,3,255,255,255,255,0,0};
 return n == 8 && !memcmp(p, code, 8);
}
''' + tokens + helpers + r'''
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)
typedef struct Buffer Buffer;
typedef struct {
 HRESULT (__stdcall *QueryInterface)(Buffer *,const void *,void **);
 ULONG (__stdcall *AddRef)(Buffer *); ULONG (__stdcall *Release)(Buffer *);
 void *(__stdcall *GetBufferPointer)(Buffer *); DWORD (__stdcall *GetBufferSize)(Buffer *);
} BufferVtbl;
struct Buffer { const BufferVtbl *v; };
typedef HRESULT (__stdcall *assemble_t)(const char *,UINT,const void *,void *,DWORD,Buffer **,Buffer **);
int main(int argc, char **argv) {
 if (argc == 2) {
  FILE *f=fopen(argv[1],"rb"); uint32_t len, n=0, failed=0;
  CHECK(f != NULL);
  while (fread(&len,4,1,f)==1) {
   CHECK(len>=8 && len<=sizeof mem-64 && fread(mem+64,1,len,f)==len);
   limit=64+len; uint32_t version=MEM32(64); int pixel=(version>>16)==0xffffu;
   uint32_t got=(version>>16)==0x5458u ? d3d_shader_bytecode_size(64) : validated_shader_size(64,pixel); ++n;
   if(got!=len) { if(failed<20) printf("FAIL corpus index %u version %08x length %u got %u\n",n,version,len,got); ++failed; }
  }
  fclose(f); printf("corpus checked %u rejected %u\n",n,failed); return failed ? 1 : 0;
 }
 const uint32_t v=64; uint32_t *w=(uint32_t *)(mem+v); limit=sizeof mem;
 CHECK(!validated_shader_size(0,1));
 w[0]=0x000209d5; w[1]=0xffff; CHECK(!validated_shader_size(v,1));
 w[0]=0xffff0300; w[1]=0x02000001; w[2]=0x80000000; w[3]=0x80000000; w[4]=0xffff;
 CHECK(validated_shader_size(v,1)==20); CHECK(!validated_shader_size(v,0));
 w[0]=0xffff03ff; CHECK(validated_shader_size(v,1)==20);
 w[0]=0xfffe02ff; CHECK(validated_shader_size(v,0)==20);
 w[0]=0xfffe03ff; CHECK(validated_shader_size(v,0)==20);
 w[0]=0xffff02ff; CHECK(validated_shader_size(v,1)==20);
 w[0]=0xffff0302; CHECK(!validated_shader_size(v,1));
 w[0]=0xfffe0101; w[1]=1; w[2]=0xc00f0000; w[3]=0xa1e40051; w[4]=0xffff; limit=v+20;
 CHECK(validated_shader_size(v,0)==20); CHECK(!validated_shader_size(v,1));
 w[3]=0xa1e40000; CHECK(validated_shader_size(v,0)==20);
 w[0]=0xffff0104; w[3]=0x81e40000; CHECK(validated_shader_size(v,1)==20);
 /* DEF immediate values and comments may contain an apparent END. */
 limit=sizeof mem; w[0]=0xfffe0101; w[1]=0x51; w[2]=0xa00f0000; w[3]=0xffff; w[4]=0; w[5]=0; w[6]=0; w[7]=0xffff;
 CHECK(validated_shader_size(v,0)==32);
 w[1]=0x0002fffe; w[2]=0xffff; w[3]=0; w[4]=0xffff; limit=v+20; CHECK(validated_shader_size(v,0)==20);
 limit=sizeof mem; w[0]=0xffff0300; w[1]=1; w[2]=0xffff; CHECK(!validated_shader_size(v,1));
 w[1]=2; CHECK(!validated_shader_size(v,1)); /* operandless ADD */
 w[0]=0xffff0300; limit=v+16; CHECK(!validated_shader_size(v,1));
 limit=sizeof mem; w[1]=0x7ffffffe; CHECK(!validated_shader_size(v,1));
 void_shader_image_ref_write(mem+v,1,123); CHECK(validated_shader_size(v,1)==16); CHECK(!validated_shader_size(v,0));
 void_shader_token_write(mem+v,123,7,0); CHECK(validated_shader_size(v,0)==32); CHECK(!validated_shader_size(v,1));
 memcpy(mem+v,void_cover_ps_bc,20); CHECK(validated_shader_size(v,1)==20); CHECK(!validated_shader_size(v,0));
 HMODULE dll=LoadLibraryA("d3dx9_36.dll"); CHECK(dll);
 assemble_t assemble=(assemble_t)GetProcAddress(dll,"D3DXAssembleShader"); CHECK(assemble);
 const char *real[]={"vs_1_1\nmov oPos, c81\n", "vs_1_1\nmov oPos, -c0\n", "ps_1_4\nmov r0, -v0\n",
                     "vs_2_sw\nmov oPos, c0\n", "ps_3_sw\nmov oC0, c0\n",
                     "vs_3_sw\ndcl_position o0\nmov o0, c0\n", "ps_2_sw\nmov oC0, c0\n"};
 for(unsigned i=0;i<sizeof real/sizeof real[0];++i) {
  Buffer *code=NULL,*errors=NULL; HRESULT hr=assemble(real[i],(UINT)strlen(real[i]),NULL,NULL,0,&code,&errors);
  if(FAILED(hr) || !code) { printf("FAIL assemble %s hr=%08lx\n",real[i],hr); return 1; }
  uint32_t n=code->v->GetBufferSize(code); CHECK(n<=sizeof mem-v); memcpy(mem+v,code->v->GetBufferPointer(code),n);
  limit=v+n; CHECK(validated_shader_size(v,i==2 || i==4 || i==6)==n);
  code->v->Release(code); if(errors)errors->v->Release(errors);
 }
 puts("PASS shader guest validation"); return 0;
}
'''
with tempfile.TemporaryDirectory() as td:
 p=Path(td); (p/'probe.c').write_text(probe,encoding='utf8'); compiler,env,_=compiler_environment()
 r=subprocess.run([str(compiler),'/nologo','/std:c11','/I'+str(ROOT/'android/host'),str(p/'probe.c'),'/Fo'+str(p/'probe.obj'),'/Fe'+str(p/'probe.exe')],cwd=ROOT,env=env,capture_output=True,text=True)
 if r.returncode: raise SystemExit(r.stdout+r.stderr)
 subprocess.run([str(p/'probe.exe')],check=True)
 if len(sys.argv)>1:
  subprocess.run([str(p/'probe.exe'),str(Path(sys.argv[1]).resolve())],check=True)
