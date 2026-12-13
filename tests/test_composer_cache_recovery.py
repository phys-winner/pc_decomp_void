"""Probe image-composer invalid-record recovery and reference transfer."""
from pathlib import Path
import subprocess,sys,tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_x86_incremental import compiler_environment
s=(ROOT/'android/host/renderer_native.c').read_text(encoding='utf8')
start=s.index('static _Thread_local uint32_t composer_pending_entry;')
end=s.index('\n#endif',start)
body=s[start:end]
probe=r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#define _Thread_local __declspec(thread)
static unsigned char m[16384];
static uint32_t g_esp,g_eax,g_cur_func;
#define MEM32(p) (*(uint32_t *)(m+(p)))
#define MEM8(p) (*(uint8_t *)(m+(p)))
#define GPTR(p) (m+(p))
static int void_vm_readable(uint32_t p,uint32_t n) {return p<=sizeof m && n<=sizeof m-p;}
static int void_vm_writable(uint32_t p,uint32_t n) {return void_vm_readable(p,n);}
static uint32_t next_alloc=2048;
static int fail_guest,fail_host;
static uint32_t void_galloc(uint32_t n) { uint32_t p=next_alloc; if(fail_guest)return 0; next_alloc+=n+4; return next_alloc<=sizeof m ? p : 0; }
static void void_gfree(uint32_t p) {(void)p;}
static void *test_malloc(size_t n) { return fail_host ? NULL : malloc(n); }
#define malloc test_malloc
static void void_log(const char *fmt,...) {(void)fmt;}
static uint32_t insert_result;
void COMPOSER_CACHE_LOOKUP_LIFTED(void) { MEM32(200)=300; ++MEM32(312); g_eax=200; }
void COMPOSER_CACHE_INSERT_LIFTED(void) { MEM32(220)=insert_result; g_eax=220; }
''' + body + r'''
#define CHECK(x) do {if(!(x)){printf("FAIL %d %s\n",__LINE__,#x);return 1;}}while(0)
int main(void) {
 g_esp=100; MEM32(108)=200; MEM32(300)=400; MEM32(304)=10; MEM32(312)=4;
 MEM32(400+0x38)=500; MEM32(500)=600; MEM32(500+0x10)=700; MEM32(600+0x10)=COMPOSER_VIEW_GETTER_VA;
 MEM8(710)=1; MEM32(711)=7662;g_cur_func=COMPOSER_CTOR_VA;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==300 && MEM32(312)==5);
 --MEM32(312); MEM32(711)=0;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==0 && MEM32(312)==5);
 g_cur_func=COMPOSER_GENERATOR_VA;insert_result=0;g_eax=800;MEM32(800)=900;MEM32(804)=34;memset(m+900,0xa5,34);
 COMPOSER_CACHE_INSERT();CHECK(MEM32(220)!=0 && MEM32(220)!=300 && MEM32(312)==4);
 uint32_t copy=MEM32(220), owner=MEM32(copy), view=MEM32(owner+0x38), data=MEM32(view+0x10);
 CHECK(MEM32(copy+4)==0 && MEM32(copy+12)==1 && !memcmp(m+data,m+900,34));
 g_cur_func=COMPOSER_CTOR_VA;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==0 && MEM32(312)==5);
 g_cur_func=COMPOSER_GENERATOR_VA;insert_result=900;COMPOSER_CACHE_INSERT();CHECK(MEM32(220)==900 && MEM32(312)==4);
 /* An unwound regeneration releases its held reference at the next lookup,
  * even when that lookup finds a healthy record. */
 g_cur_func=COMPOSER_CTOR_VA;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==0 && MEM32(312)==5);
 MEM32(711)=7662;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==300 && MEM32(312)==5 && !composer_pending_entry);
 --MEM32(312);MEM32(711)=0;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==0 && MEM32(312)==5);
 g_cur_func=COMPOSER_GENERATOR_VA;insert_result=0;g_eax=800;fail_guest=1;COMPOSER_CACHE_INSERT();
 CHECK(MEM32(220)==0 && MEM32(312)==4 && !composer_pending_entry);fail_guest=0;
 g_cur_func=COMPOSER_CTOR_VA;COMPOSER_CACHE_LOOKUP();g_cur_func=COMPOSER_GENERATOR_VA;g_eax=800;fail_host=1;COMPOSER_CACHE_INSERT();
 CHECK(MEM32(220)==0 && MEM32(312)==4 && !composer_pending_entry);fail_host=0;
 g_cur_func=0x11111111;COMPOSER_CACHE_LOOKUP();CHECK(MEM32(200)==300 && MEM32(312)==5);
 puts("PASS image-composer recovery and reference transfer");return 0;
}
'''
header=(ROOT/'generated/tension/release_overrides.h').read_text(encoding='utf8')
expected={'COMPOSER_CACHE_LOOKUP':'sub_1622F650','COMPOSER_CACHE_INSERT':'sub_162304D0',
          'COMPOSER_CTOR_VA':'0x161A1C20u','COMPOSER_GENERATOR_VA':'0x161A0A10u',
          'COMPOSER_VIEW_GETTER_VA':'0x12026270u'}
for name,value in expected.items():
 assert f'#define {name} {value}' in header, (name,value)
assert '#if defined(COMPOSER_CACHE_LOOKUP)' in s
for edition,definitions in [('2009', '''
#define COMPOSER_CACHE_LOOKUP sub_1622FD40
#define COMPOSER_CACHE_LOOKUP_LIFTED sub_1622FD40_lifted
#define COMPOSER_CACHE_INSERT sub_16230BC0
#define COMPOSER_CACHE_INSERT_LIFTED sub_16230BC0_lifted
#define COMPOSER_CTOR_VA 0x161A20C0u
#define COMPOSER_GENERATOR_VA 0x161A0EB0u
#define COMPOSER_VIEW_GETTER_VA 0x12026040u
'''),('tension',header)]:
 with tempfile.TemporaryDirectory() as d:
  p=Path(d);(p/'probe.c').write_text(definitions+probe,encoding='utf8');cc,env,_=compiler_environment()
  result=subprocess.run([str(cc),'/nologo','/std:c11',str(p/'probe.c'),'/Fo'+str(p/'probe.obj'),'/Fe'+str(p/'probe.exe')],cwd=ROOT,env=env,capture_output=True,text=True)
  if result.returncode:raise SystemExit(edition+': '+result.stdout+result.stderr)
  subprocess.run([str(p/'probe.exe')],check=True)
  print('PASS',edition)
