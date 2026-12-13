"""Probe production view bookkeeping, page refresh and guard contracts."""
from pathlib import Path
import subprocess,sys,tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from build_x86_incremental import compiler_environment
from test_runtime_handoff import export_body
s=(ROOT/'android/host/files.c').read_text(encoding='utf8')
k=(ROOT/'android/host/kernel32.c').read_text(encoding='utf8')
body=s[s.index('typedef struct mapping_t {'):s.index("/* The installation's files")]
for needle in ['host_grow_file(fd, (off_t)size, &err)', 'views_prevent_shrink(target.st_dev, target.st_ino, 0)',
 'views_prevent_shrink(st.st_dev, st.st_ino, (uint64_t)pos)', 'm->whole_file ? (uint64_t)st.st_size : m->size',
 'size > maximum - offset', 'size > (uint64_t)st.st_size - offset', 'mapping_resizing(m->dev, m->ino)',
 'while (*link && (*link)->base != base)', 'view->mapping = m; ++m->refs', 'mapping_release(v->mapping)']:
 assert needle in s,needle
assert 'void_files_view_overlaps(ARG(0), ARG(1))' in k
create=s[s.index('static uint32_t create_file('):s.index('#define K32')]
assert create.index('views_prevent_shrink(target.st_dev') < create.index('open(host, oflags, 0664)')
grow=s[s.index('static int host_grow_file'):s.index('static int host_unlink')]
assert grow.index('pthread_mutex_lock(&file_mutation_lock)') < grow.index('fstat(fd, &st)') < grow.index('ftruncate(fd, length)') < grow.index('pthread_mutex_unlock(&file_mutation_lock)')
probe=r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#include <errno.h>
typedef int dev_t; typedef int ino_t; typedef int64_t off_t;
struct stat { dev_t st_dev; ino_t st_ino; int64_t st_size; };
typedef struct {int fd; dev_t dev; ino_t ino; int identity_valid;} file_t;
#define PROT_READ 1
#define PROT_WRITE 2
#define MADV_DONTNEED 4
#define POSIX_FADV_DONTNEED 4
#define _SC_PAGESIZE 30
#define GUEST_PAGE 0x1000u
static unsigned char memory[0x20000];
#define GPTR(x) (memory+(x))
static int stats,drops,advice,events,closes; static uint32_t writable_page; static int64_t reported_size=0x5000;
static int close(int fd) {(void)fd;++closes;return 0;}
static int void_vm_writable(uint32_t p,uint32_t n) {(void)n;return writable_page && p==writable_page;}
static int fstat(int fd,struct stat *st) {++stats;if(fd==99)return -1;st->st_dev=1;st->st_ino=fd==7?3:2;st->st_size=reported_size;return 0;}
static int madvise(void *p,size_t n,int mode) {(void)p;(void)n;(void)mode;++drops;events=events*10+1;return 0;}
static int posix_fadvise(int fd,off_t off,off_t len,int mode) {(void)fd;(void)off;(void)len;(void)mode;++advice;events=events*10+2;return 0;}
static long sysconf(int n) {(void)n;return 0x4000;}
static void void_log(const char *fmt,...) {(void)fmt;}
''' + body + r'''
#define VOID_OBJ_MAPPING 1
#define ERROR_INVALID_HANDLE_ 6
#define ERROR_ACCESS_DENIED_ 5
#define ERROR_INVALID_PARAMETER_ 87
#define ERROR_NOT_ENOUGH_MEMORY_ 8
#define VLOG(...) ((void)0)
static uint32_t args[5], last_error, mapped_length, unmaps;
#define ARG(i) args[i]
typedef struct {void *data;} void_object;
static void_object obj; static mapping_t *object_mapping;
static void_object *void_handle_get(uint32_t h,int kind) {(void)kind;return h==1 ? &obj : 0;}
static void void_set_last_error(uint32_t err) {last_error=err;}
static uint32_t void_vm_map_file(int fd,uint64_t off,uint32_t len,int writable,int shared) {(void)fd;(void)off;(void)writable;(void)shared;mapped_length=len;return 0x10000;}
static int void_vm_unmap_file(uint32_t base) {(void)base;++unmaps;return 1;}
static uint32_t probe_map(void)
''' + export_body(s,'MapViewOfFile') + r'''
static uint32_t probe_unmap(void)
''' + export_body(s,'UnmapViewOfFile') + r'''
#define CHECK(x) do {if(!(x)){printf("FAIL %d %s\n",__LINE__,#x);return 1;}}while(0)
int main(void) {
 file_t f={.fd=3};file_views_changed(&f,0,1);CHECK(stats==0);
 mapping_t m={.fd=14,.refs=2,.dev=1,.ino=2}, foreign={.fd=15,.refs=1,.dev=1,.ino=3};
 uint8_t history=0;
 mapped_view x={.base=0x4000,.span=0x8000,.length=0x8000,.offset=0,.mapping=&m,.prot=PROT_READ,.shared=1,.ever_writable=&history};
 mapped_view alias={.base=0xc000,.span=0x8000,.length=0x8000,.offset=0,.mapping=&m,.prot=PROT_READ,.shared=1};
 mapped_view private_view={.base=0x1000,.span=0x1000,.length=0x1000,.mapping=&foreign,.prot=PROT_READ,.shared=0};
 x.next=&alias;alias.next=&private_view;file_views=&x;
 CHECK(views_prevent_shrink(1,2,0x4000));CHECK(!views_prevent_shrink(1,2,0x8000));
 CHECK(void_files_view_overlaps(0x4000,0));CHECK(!void_files_view_overlaps(0x2000,0));
 pending_resize pend={.dev=1,.ino=2};file_resizes=&pend;CHECK(mapping_resizing(1,2)&&!mapping_resizing(1,3));file_resizes=0;
 file_views_changed(&f,0x4000,0x4001);CHECK(stats==1 && drops==2 && advice==1 && events==112);
 drops=advice=events=0;file_views_changed(&f,0x4001,0x4002);CHECK(stats==1 && drops==2 && advice==1);
 writable_page=0x5000;drops=advice=events=0;file_views_changed(&f,0,0x8000);CHECK(drops==3 && advice==2);writable_page=0;
 void_files_note_protect(0x5000,0x1000,0x04);CHECK(history==2);
 drops=advice=events=0;file_views_changed(&f,0,0x8000);CHECK(drops==3 && advice==2);
 drops=advice=events=0;file_views_changed(&f,0x10000,0x10001);CHECK(!drops && !advice);
 file_t no_match={.fd=7};drops=advice=0;file_views_changed(&no_match,0,1);CHECK(!drops && !advice);int calls=stats;file_views_changed(&no_match,0,1);CHECK(stats==calls);
 mapping_t *owned=calloc(1,sizeof *owned);owned->fd=88;owned->refs=2;mapping_release(owned);CHECK(!closes);mapping_release(owned);CHECK(closes==1);

 file_views=0;object_mapping=calloc(1,sizeof *object_mapping);object_mapping->fd=14;object_mapping->refs=1;object_mapping->size=0x1000;
 obj.data=&object_mapping;args[0]=1;args[1]=4;args[2]=args[3]=0;args[4]=0x2000;
 CHECK(!probe_map() && !mapped_length);args[4]=0x1000;CHECK(probe_map()==0x10000 && mapped_length==0x1000);
 args[0]=0x10001;CHECK(!probe_unmap() && !unmaps);args[0]=0x10000;CHECK(probe_unmap() && unmaps==1);
 args[0]=1;args[4]=0;object_mapping->whole_file=1;reported_size=0x5000;CHECK(probe_map()==0x10000 && mapped_length==0x5000);
 args[0]=0x10000;CHECK(probe_unmap());reported_size=0x1000;args[0]=1;CHECK(probe_map()==0x10000 && mapped_length==0x1000);
 args[0]=0x10000;CHECK(probe_unmap());mapping_release(object_mapping);
 object_mapping=calloc(1,sizeof *object_mapping);object_mapping->fd=91;object_mapping->refs=1;object_mapping->size=0x1000;
 obj.data=&object_mapping;args[0]=1;args[4]=0;CHECK(probe_map()==0x10000);int closed_before=closes;
 mapping_release(object_mapping);CHECK(closes==closed_before);args[0]=0x10000;CHECK(probe_unmap() && closes==closed_before+1);
 puts("PASS mapping lifetime, size caps, shrink, exact view, cached inode, page filtering, protection and aliases");return 0;
}
'''
with tempfile.TemporaryDirectory() as d:
 p=Path(d);(p/'probe.c').write_text(probe,encoding='utf8');cc,env,_=compiler_environment()
 r=subprocess.run([str(cc),'/nologo','/std:c11',str(p/'probe.c'),'/Fo'+str(p/'probe.obj'),'/Fe'+str(p/'probe.exe')],cwd=ROOT,env=env,capture_output=True,text=True)
 if r.returncode:raise SystemExit(r.stdout+r.stderr)
 subprocess.run([str(p/'probe.exe')],check=True)

# Exercise the exact size-check/resize routine with a concurrent append already
# completed before it obtains the lock, and with an actual growth request.
grow_probe = r"""
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
typedef int64_t off_t;
struct stat { off_t st_size; };
static int file_mutation_lock, held, truncations; static off_t length_now;
static void void_blocking_begin(void) {} static void void_blocking_end(void) {}
static int pthread_mutex_lock(int *p) {(void)p;held=1;return 0;}
static int pthread_mutex_unlock(int *p) {(void)p;held=0;return 0;}
static int fstat(int fd,struct stat *st) {(void)fd;if(!held)return -1;st->st_size=length_now;return 0;}
static int ftruncate(int fd,off_t size) {(void)fd;if(!held)return -1;length_now=size;++truncations;return 0;}
""" + grow + r"""
int main(void) {
 int err=0;length_now=12288;
 if(host_grow_file(3,8192,&err) || length_now!=12288 || truncations)return 1;
 if(host_grow_file(3,16384,&err) || length_now!=16384 || truncations!=1)return 2;
 puts("PASS grow-only resize preserves preceding append");return 0;
}
"""
with tempfile.TemporaryDirectory() as d:
 p=Path(d);(p/'grow.c').write_text(grow_probe,encoding='utf8');cc,env,_=compiler_environment()
 r=subprocess.run([str(cc),'/nologo','/std:c11',str(p/'grow.c'),'/Fo'+str(p/'grow.obj'),'/Fe'+str(p/'grow.exe')],cwd=ROOT,env=env,capture_output=True,text=True)
 if r.returncode:raise SystemExit(r.stdout+r.stderr)
 subprocess.run([str(p/'grow.exe')],check=True)
