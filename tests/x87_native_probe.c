/* Run shipped x86 code on this PC's CPU and compare the complete x87 register
 * file, popped slots included, with the lifted C on the port's runtime model.
 * 32-bit program: module sections sit at their lifted addresses. */
#define RECOMP_GENERATED_CODE
#include "runtime-fixture.h"
#include <assert.h>
#include <windows.h>

uint32_t g_eax, g_ecx, g_edx, g_ebx, g_esp, g_ebp, g_esi, g_edi, g_fs_base, g_gs_base, g_cur_func;
ptrdiff_t g_mem_base;
double g_st[8]; int64_t g_st_i64[8]; int g_fp_top; uint16_t g_fpu_cw;
uint16_t g_fpu_sw, g_fpu_tw=0xffff; unsigned g_fpu_top_bias;
uint16_t g_seg_cs, g_seg_ds, g_seg_es, g_seg_fs, g_seg_gs, g_seg_ss;
uint64_t g_mm[8]; xmm_t g_xmm[8]; uint32_t g_mxcsr;
uint32_t g_flag_k, g_flag_a, g_flag_b, g_flag_cf;
int void_fpu_cmp;
uint32_t g_icall_trace[ICALL_TRACE_SIZE], g_icall_from[ICALL_TRACE_SIZE], g_icall_trace_idx, g_icall_count;
uint32_t g_enter_trace[RECOMP_ENTER_SIZE], g_enter_idx, g_backedges;
void (*recomp_yield_hook)(void);
const recomp_dispatch_entry_t recomp_dispatch_table[] = {{0, NULL}};
const uint32_t recomp_dispatch_count = 0;
void recomp_trace_enter(uint32_t va) { (void)va; }
int void_lift32_span(uintptr_t memory, unsigned bytes, unsigned write, uint32_t pc) {
    (void)memory;(void)bytes;(void)write;(void)pc; return 1;
}
recomp_func_t void_resolve(uint32_t va) { (void)va; assert(0); return NULL; }
/* LIFTED */
#undef eax
#undef ecx
#undef edx
#undef ebx
#undef esp
#undef ebp
#undef esi
#undef edi

#define BASE 0x20000000u
#define SIZE 0x40000u
#define SP (BASE + 0x3f000u)
#define OBJECT (BASE + 0x1000u)
#define RECORDS (BASE + 0x2000u)
#define OUTPUT (BASE + 0x20000u)
#define PTR(a) ((unsigned char *)(uintptr_t)(a))
static unsigned char initial[SIZE], wanted[SIZE];

/* state handed to the CPU and back */
static uint32_t n_eax, n_ecx, n_edx, n_ebx, n_esp, n_ebp, n_esi, n_edi, n_target, saved_esp;
static unsigned char image_in[108], image_out[108], xmm_in[128], xmm_out[128];

/* The lifted address space has no caller: the original code returns here. */
__declspec(naked) static void native_done(void) {
    __asm {
        mov n_eax, eax
        mov n_ecx, ecx
        mov n_edx, edx
        mov n_ebx, ebx
        mov n_ebp, ebp
        mov n_esi, esi
        mov n_edi, edi
        mov n_esp, esp
        mov esp, saved_esp
        lea eax, xmm_out
        movups [eax], xmm0
        movups [eax+16], xmm1
        movups [eax+32], xmm2
        movups [eax+48], xmm3
        movups [eax+64], xmm4
        movups [eax+80], xmm5
        movups [eax+96], xmm6
        movups [eax+112], xmm7
        fnsave image_out
        popad
        ret
    }
}

__declspec(naked) static void run_native(void) {
    __asm {
        pushad
        mov saved_esp, esp
        mov eax, n_esp
        lea ecx, native_done
        mov [eax], ecx
        lea eax, xmm_in
        movups xmm0, [eax]
        movups xmm1, [eax+16]
        movups xmm2, [eax+32]
        movups xmm3, [eax+48]
        movups xmm4, [eax+64]
        movups xmm5, [eax+80]
        movups xmm6, [eax+96]
        movups xmm7, [eax+112]
        frstor image_in
        mov eax, n_eax
        mov ecx, n_ecx
        mov edx, n_edx
        mov ebx, n_ebx
        mov ebp, n_ebp
        mov esi, n_esi
        mov edi, n_edi
        mov esp, n_esp
        jmp dword ptr [n_target]
    }
}

static uint32_t random_state = 0x5ad137c1u;
static uint32_t random32(void) {
    random_state ^= random_state << 13; random_state ^= random_state >> 17;
    random_state ^= random_state << 5; return random_state;
}
static void put_float(uint32_t at, float v) { memcpy(PTR(at), &v, 4); }
static void put_u32(uint32_t at, uint32_t v) { memcpy(PTR(at), &v, 4); }

static void machine(int depth) {
    for (unsigned i=0;i<SIZE;i++) PTR(BASE)[i]=(unsigned char)random32();
    g_eax=random32(); g_edx=random32(); g_ebx=random32(); g_ebp=random32(); g_esi=random32();
    g_ecx=OBJECT; g_edi=OUTPUT; g_esp=SP;
    g_flag_k=FK_EFLAGS; g_flag_a=0; g_flag_b=0; g_flag_cf=0;
    for (unsigned i=0;i<8;i++) {
        for (unsigned j=0;j<4;j++) g_xmm[i].u32[j]=random32();
        g_st[i]=(int32_t)random32()/65536.0+1.0/131072; g_st_i64[i]=0;
    }
    g_fp_top=depth; g_fpu_cw=0x27f; g_fpu_sw=0; void_fpu_cmp=0x10000; g_mxcsr=0x1f80;
    g_fpu_top_bias=random32()&7; g_fpu_tw=0xffff;
    for (int i=0;i<depth;i++) g_fpu_tw&=(uint16_t)~(3u<<(2*((g_fpu_top_bias-(unsigned)depth+(unsigned)i)&7)));
}

/* An FSAVE image of the model, without resetting it. */
static void model_image(unsigned char *p) {
    uint16_t sw=lift32_status(), tw=lift32_tags();
    memset(p,0,108); memcpy(p,&g_fpu_cw,2); memcpy(p+4,&sw,2); memcpy(p+8,&tw,2);
    for (unsigned i=0;i<8;i++) lift32_store_register(p+28+10*i,i);
}

static unsigned cases, zeroing_wrong, dead_slots;
static void compare(const char *name, void (*lifted)(void), uint32_t target) {
    memcpy(initial,PTR(BASE),SIZE);
    model_image(image_in);
    uint16_t empty_sw; memcpy(&empty_sw,image_in+4,2);
    n_eax=g_eax;n_ecx=g_ecx;n_edx=g_edx;n_ebx=g_ebx;n_esp=g_esp;n_ebp=g_ebp;n_esi=g_esi;n_edi=g_edi;
    n_target=target; memcpy(xmm_in,g_xmm,128);
    uint32_t back; memcpy(&back,PTR(SP),4);
    run_native();
    put_u32(SP,back);
    memcpy(wanted,PTR(BASE),SIZE);
    memcpy(PTR(BASE),initial,SIZE);
    lifted();
    uint32_t got[]={g_eax,g_ecx,g_edx,g_ebx,g_esp,g_ebp,g_esi,g_edi};
    uint32_t cpu[]={n_eax,n_ecx,n_edx,n_ebx,n_esp,n_ebp,n_esi,n_edi};
    unsigned char model[108]; model_image(model);
    int bad=0;
    for (unsigned i=0;i<8;i++) if (got[i]!=cpu[i]) {printf("%s case %u: gpr %u lifted %08x cpu %08x\n",name,cases,i,got[i],cpu[i]);bad=1;}
    for (unsigned i=0;i<SIZE;i++) if (PTR(BASE)[i]!=wanted[i]) {printf("%s case %u: memory +%x lifted %02x cpu %02x\n",name,cases,i,PTR(BASE)[i],wanted[i]);bad=1;break;}
    if (memcmp(g_xmm,xmm_out,128)) {printf("%s case %u: xmm differs\n",name,cases);bad=1;}
    uint16_t sw,csw,tw,ctw; memcpy(&sw,model+4,2);memcpy(&csw,image_out+4,2);memcpy(&tw,model+8,2);memcpy(&ctw,image_out+8,2);
    if ((sw^csw)&0x3800 || tw!=ctw) {printf("%s case %u: top/tags lifted %04x/%04x cpu %04x/%04x\n",name,cases,sw,tw,csw,ctw);bad=1;}
    for (unsigned i=0;i<8;i++) {
        if (memcmp(model+28+10*i,image_out+28+10*i,10)) {
            double a=fp_ld80(model+28+10*i),b=fp_ld80(image_out+28+10*i);
            printf("%s case %u: st(%u) lifted %.17g cpu %.17g\n",name,cases,i,a,b);bad=1;
        }
        unsigned p=((csw>>11)+i)&7;
        if (((ctw>>(2*p))&3)==3 && memcmp(image_in+28+10*i,image_out+28+10*i,10)) {
            static const unsigned char zero[10]; ++dead_slots;
            if (memcmp(image_out+28+10*i,zero,10)) ++zeroing_wrong;
        }
    }
    if (bad) exit(1);
    ++cases;
}

int main(int argc, char **argv) {
    assert(VirtualAlloc((void*)(uintptr_t)BASE,SIZE,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE)==(void*)(uintptr_t)BASE);
    for (int i=1;i<argc;i++) { /* address, size, data per file */
        FILE *f=fopen(argv[i],"rb"); assert(f); uint32_t head[2]; assert(fread(head,4,2,f)==2);
        void *at=VirtualAlloc((void*)(uintptr_t)(head[0]&~0xffffu),head[1]+(head[0]&0xffffu),MEM_RESERVE|MEM_COMMIT,PAGE_EXECUTE_READWRITE);
        assert(at==(void*)(uintptr_t)(head[0]&~0xffffu)); fread(PTR(head[0]),1,head[1],f); fclose(f);
    }
    /* Runtime noise tables, as in particle_fpu_probe.c. */
    for (unsigned i=0;i<256;++i) {
        put_u32(0x1635ff38u+i*4,(i*37u+17u)&255u); put_float(0x16362f68u+i*4,((int)i-128)/128.f);
    }
    for (unsigned n=0;n<3000;++n) {
        unsigned count=n%9, type=n%3;
        machine((int)(random32()%6)); /* two constants and up to three more slots */
        if (g_fp_top>4) g_fp_top=0, g_fpu_tw=0xffff;
        put_u32(OBJECT,0); put_u32(OBJECT+4,RECORDS); put_u32(OBJECT+8,RECORDS+24*count); put_u32(SP+4,random32());
        for (unsigned i=0;i<count;++i) {
            uint32_t at=RECORDS+i*24;
            put_u32(at,i%64); put_u32(at+4,random32()); put_u32(at+8,type);
            put_float(at+12,(int32_t)(random32()%2049)-1024); put_float(at+16,(int32_t)(random32()%2049)-1024);
            if (type==1) put_float(at+20,(int32_t)(random32()%2049)-1024); else put_u32(at+20,random32());
        }
        compare("particle",sub_160902D0,0x160902D0u);
    }
    unsigned particle=cases;
    for (unsigned n=0;n<3000;++n) {
        unsigned used=n%30;
        machine((int)(random32()%8));
        put_u32(OBJECT+20,RECORDS); put_u32(OBJECT+24,RECORDS+used*28); put_u32(OBJECT+28,RECORDS+(used+1+n%2)*28);
        put_u32(SP+4,OUTPUT); put_u32(SP+8,OUTPUT+64);
        for (unsigned i=0;i<3;i++) {put_u32(OUTPUT+i*4,random32()&0xfeffffffu);put_u32(OUTPUT+64+i*4,random32()&0xfeffffffu);}
        compare("append",sub_181802C0,0x181802C0u);
    }
    printf("PASS original x86 on the CPU: particle %u, append %u cases; memory, GPR, XMM, ST(0..7) bytes, TOP and tags equal; "
           "popped slots rewritten %u, nonzero on the CPU %u\n",particle,cases-particle,dead_slots,zeroing_wrong);
    assert(zeroing_wrong>dead_slots/2);
    return 0;
}
